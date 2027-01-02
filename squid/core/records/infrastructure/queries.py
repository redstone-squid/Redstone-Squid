"""Public queries over published record results."""

from collections import defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, ClassVar, cast, get_args

from sqlalchemy import (
    BigInteger,
    ColumnElement,
    Integer,
    NotNullable,
    Select,
    String,
    and_,
    any_,
    case,
    exists,
    false,
    func,
    literal,
    not_,
    or_,
    select,
    text,
    true,
    tuple_,
    union_all,
)
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.postgresql import ARRAY, JSONPATH
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased
from sqlalchemy.sql.selectable import LateralFromClause, ScalarSelect
from whenever import Instant

from squid.core.builds.domain import (
    ANY_DOOR_OPENING,
    DOOR_ORIENTATIONS,
    EXTENDER_DIRECTIONS,
    FLIPPABLE_ORIENTATIONS,
    AttachmentKind,
    BuildStatus,
    DoorOpeningFilter,
    RestrictionTypeLiteral,
)
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.opening_filter import SUGGESTED_OPENINGS
from squid.core.builds.domain.openings import Opening
from squid.core.builds.infrastructure.listing import (
    MOVEMENT_MEASUREMENTS,
    best_movement,
    door_opening_conditions,
    filter_measurements,
    has_attachments,
)
from squid.core.builds.models import Build, BuildCredit
from squid.core.creators.models import CreditedNameEntry
from squid.core.filters import MatchMode, SetMatchMode
from squid.core.pagination import FIRST_PAGE, MAX_PAGE_OFFSET, PageAnchor, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.records.application.doors.multi_size_records import MultiSizeWins
from squid.core.records.application.read_models import (
    ALL_RECORDS,
    ListedRecord,
    RecordCategoryChoices,
    RecordCriterionTab,
    RecordEditionReleases,
    RecordFilterOption,
    RecordGrouping,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
    RecordPage,
    RecordReleaseAlias,
    RecordVariants,
    ReleaseRun,
    SavedRecord,
    SavedSize,
)
from squid.core.records.application.results import RecordInScope, RecordResult, RecordStatus
from squid.core.records.domain import RecordCriterion, RecordVersionShortcut
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.holdings import BuildHoldings
from squid.core.records.domain.models import RECORD_KINDS, RELEASE_KEY, RecordRelease
from squid.core.records.infrastructure import reads
from squid.core.records.infrastructure.reads import (
    current_rows,
    describe_results,
    record_criteria,
    record_in_scope,
    release_runs,
    titled_records,
)
from squid.core.records.infrastructure.variants import record_variants
from squid.core.records.models import RecordRecomputeQueueItem, RecordTitle, RecordVersionAlias
from squid.core.records.timeline_models import (
    Record,
    RecordCategory,
    TimelineCurrent,
    TimelineOutcome,
    TimelineOutcomeBuild,
    TimelinePublication,
    TimelinePublishedOutcome,
)
from squid.core.schematics.domain.flight import Flight
from squid.core.search.domain import SearchRequest, SearchScope
from squid.core.search.infrastructure.repository import PostgresSearchBackend
from squid.core.tags.domain import TagModerationStatus, TagSemanticKind
from squid.core.tags.domain.models import TagLink
from squid.core.tags.models import TagAssignment, TagDefinition, TagImplication, TagSlug
from squid.core.versions.domain import Edition
from squid.core.versions.models import Version

# The source revisions change in the same transaction as the rows they describe.
_LISTING_REVISION = text("""
    SELECT (SELECT oid FROM pg_database WHERE datname = current_database()),
           string_agg(revision::text, ',' ORDER BY source) FROM record_listing_revisions
""")


class PostgresRecordQueries:
    """Public reads of published results: listings, series, filter choices and holder changes."""

    # Every records listing asks which releases have results, and answering means scanning
    # every current row, so each process keeps the last answer until the rows change.
    _covered_releases: ClassVar[tuple[tuple[Any, ...], frozenset[int]] | None] = None

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def list_releases(self) -> tuple[RecordEditionReleases, ...]:
        """List each edition's aliases and the releases with current results."""
        session = self._active_session()
        aliases = (
            await session.execute(
                select(RecordVersionAlias.name, Version)
                .join(Version, Version.id == RecordVersionAlias.version_id)
                .order_by((RecordVersionAlias.name == "up_to_date").desc(), RecordVersionAlias.name)
            )
        ).all()
        covered = await self._covered_release_ids()
        releases = await session.scalars(
            select(Version).where(Version.id.in_(covered)).order_by(Version.sort_order.desc())
        )
        by_edition: dict[str, list[RecordRelease]] = defaultdict(list)
        for release in releases:
            by_edition[release.edition].append(RecordRelease.from_version(release.id, release.release))
        return tuple(
            RecordEditionReleases(
                edition,
                tuple(
                    RecordReleaseAlias(name, RecordRelease.from_version(release.id, release.release))
                    for name, release in aliases
                    if release.edition == edition
                ),
                tuple(by_edition[edition]),
                tuple(
                    dict.fromkeys(
                        [
                            "all_time",
                            *(
                                scope
                                for name, release in aliases
                                if release.edition == edition
                                for scope in (name, release.release.number)
                            ),
                        ]
                    )
                ),
            )
            for edition in get_args(Edition)
        )

    async def _covered_release_ids(self) -> frozenset[int]:
        """The IDs of releases with current results in their edition."""
        session = self._active_session()
        fingerprint = await self.publication_marker()
        cached = PostgresRecordQueries._covered_releases
        if cached is not None and cached[0] == fingerprint:
            return cached[1]
        ranges = (
            select(RecordCategory.edition, TimelineCurrent.releases)
            .join_from(TimelineCurrent, RecordCategory, RecordCategory.id == TimelineCurrent.category_id)
            .where(TimelineCurrent.releases.is_not(None))
            .distinct()
            .subquery()
        )
        editions = (
            select(ranges.c.edition, func.range_agg(ranges.c.releases).label("covered"))
            .group_by(ranges.c.edition)
            .subquery()
        )
        covered = frozenset(
            await session.scalars(
                select(Version.id).join(
                    editions,
                    (Version.edition == editions.c.edition)
                    & editions.c.covered.bool_op("@>")(sql_cast(Version.id, Integer)),
                )
            )
        )
        if await self.publication_marker() == fingerprint:
            PostgresRecordQueries._covered_releases = fingerprint, covered
        return covered

    async def get_in_scope(
        self, record_id: int, version: str, *, at: datetime | None = None, as_published_at: datetime | None = None
    ) -> RecordInScope | None:
        return await record_in_scope(
            self._active_session(), record_id=record_id, version=version, at=at, as_published_at=as_published_at
        )

    async def list_release_runs(self, record_id: int) -> tuple[ReleaseRun, ...]:
        return await release_runs(self._active_session(), record_id)

    async def list_criteria(self, record_id: int) -> tuple[RecordCriterionTab, ...]:
        return await record_criteria(self._active_session(), record_id)

    async def list_variants(self, record_id: int, version: str) -> RecordVariants | None:
        scope = await self.scope(RecordListFilters(version=version))
        return await record_variants(self._active_session(), record_id, scope)

    async def category_tags(self, tag_ids: Collection[int]) -> tuple[Mapping[int, str], tuple[TagLink, ...]]:
        rows = await self._active_session().scalars(select(TagDefinition).where(TagDefinition.id.in_(tag_ids)))
        tags = {tag.id: tag for tag in rows}
        links = tuple(link for tag_id in tag_ids if (tag := tags.get(tag_id)) and (link := tag.page_link))
        return {tag.id: tag.slug for tag in tags.values()}, links

    async def trapdoor_id(self) -> int | None:
        return await self._active_session().scalar(TagDefinition.trapdoor_id())

    async def saved_records(
        self, categories: Collection[CategoryIdentity], criterion: RecordCriterion, scope: frozenset[int] | None
    ) -> dict[CategoryIdentity, SavedRecord]:
        openings = {c.shape.opening for c in categories if isinstance(c.shape, DoorShape) and c.shape.opening}
        category = RecordCategory
        # Few categories share an opening, so matching the rest of the identity here is cheap.
        rows = await self._active_session().execute(
            select(Record.id, category)
            .join(category, category.id == Record.category_id)
            .where(
                category.build_kind == BuildKind.DOOR,
                Record.criterion == criterion,
                tuple_(category.door_width, category.door_height, func.coalesce(category.door_depth, 1)).in_(openings),
            )
        )
        found = {row.identity: record_id for record_id, row in rows if row.identity in categories}
        current = current_rows(scope).where(TimelineCurrent.record_id.in_(found.values()))
        published = {record_id for record_id, _ in await self._active_session().execute(current)}
        return {identity: SavedRecord(id_, id_ in published) for identity, id_ in found.items()}

    async def saved_sizes(
        self, category: CategoryIdentity, criterion: RecordCriterion, scope: frozenset[int] | None
    ) -> dict[Opening, SavedSize]:
        values = RecordCategory.values(category)
        statement = (
            current_rows(scope)
            .join(TimelineOutcome, TimelineOutcome.id == TimelineCurrent.outcome_id)
            .where(
                TimelineCurrent.criterion == criterion,
                *(getattr(RecordCategory, name) == values[name] for name in RecordCategory.SERIES_COLUMNS),
            )
            .with_only_columns(TimelineCurrent.record_id, RecordCategory, TimelineOutcome.payload)
        )
        sizes: dict[Opening, SavedSize] = {}
        for record_id, row, payload in await self._active_session().execute(statement):
            shape = row.identity.shape
            opening = shape.opening if isinstance(shape, DoorShape) else None
            result = RecordResult.from_payload(payload)
            holder_ids = result.ranking.holder_ids
            if opening is None or not holder_ids:
                continue
            volume = result.measurements.get(holder_ids[0], {}).get("volume")
            sizes[opening] = SavedSize(record_id, holder_ids, volume if isinstance(volume, int) else None)
        return sizes

    async def refresh_pending(self, kind: BuildKind) -> bool:
        return bool(
            await self._active_session().scalar(select(exists().where(RecordRecomputeQueueItem.build_kind == kind)))
        )

    async def build_holdings(
        self,
        build_ids: Collection[int],
        *,
        headlines_only: bool = False,
        won: Mapping[int, MultiSizeWins] | None = None,
    ) -> dict[int, BuildHoldings]:
        return await reads.build_holdings(
            self._active_session(), await self._approved(build_ids), headlines_only=headlines_only, won=won
        )

    async def record_holders(self, build_ids: Collection[int]) -> set[int]:
        if not build_ids:
            return set()
        return set(await self._active_session().scalars(reads.record_holders(build_ids)))

    async def count_record_holders(self) -> int:
        """Count the approved builds that hold a record now."""
        holders = reads.record_holders().subquery()
        return await self._active_session().scalar(select(func.count()).select_from(holders)) or 0

    async def _approved(self, build_ids: Collection[int]) -> list[int]:
        # A build withdrawn after holding a record keeps its outcomes but shows no records.
        if not build_ids:
            return []
        approved = select(Build.id).where(Build.id.in_(build_ids), Build.submission_status == BuildStatus.APPROVED)
        return list(await self._active_session().scalars(approved))

    async def pattern_holders(self, tag_ids: Sequence[int]) -> dict[int, list[int]]:
        holders: dict[int, list[int]] = defaultdict(list)
        met = TagImplication.met_by(select(TagDefinition.id).where(TagDefinition.id.in_(tag_ids)))
        # Most tags meet a pattern on every kind, so join each tag once.
        patterns = (
            select(met.c.root_id, met.c.tag_id, func.array_agg(met.c.build_kind).label("kinds"))
            .group_by(met.c.root_id, met.c.tag_id)
            .subquery()
        )
        rows = await self._active_session().execute(
            select(patterns.c.root_id, Build.id)
            .select_from(RecordCategory)
            .join(
                patterns,
                RecordCategory.has_tag(patterns.c.tag_id) & (RecordCategory.build_kind == any_(patterns.c.kinds)),
            )
            .join(TimelineCurrent, TimelineCurrent.category_id == RecordCategory.id)
            .join(TimelineOutcomeBuild, TimelineOutcomeBuild.outcome_id == TimelineCurrent.outcome_id)
            .join(Build, Build.id == TimelineOutcomeBuild.build_id)
            .where(
                TimelineCurrent.releases.is_(None),
                ~TimelineOutcomeBuild.tied,
                Build.submission_status == BuildStatus.APPROVED,
            )
            .distinct()
            .order_by(patterns.c.root_id, Build.id.desc())
        )
        for tag_id, build_id in rows:
            holders[tag_id].append(build_id)
        return holders

    @staticmethod
    def _ordered_listing(
        current: Select[int, Version | None], sort: RecordListSort
    ) -> tuple[Select[int, int, Version], KeysetOrder]:
        listing = current.with_only_columns(TimelineCurrent.record_id, TimelineCurrent.outcome_id, Version)
        record_id = TimelineCurrent.record_id
        match sort:
            case RecordListSort.CATALOGUE | RecordListSort.TITLE:
                # Look up the latest wording directly. Repeating the filtered listing inside
                # an aggregate can make PostgreSQL rescan it for every matching record.
                latest = (
                    select(RecordTitle.inline_name)
                    .where(RecordTitle.record_id == record_id)
                    .order_by(RecordTitle.id.desc())
                    .limit(1)
                    .correlate(TimelineCurrent)
                    .lateral()
                )
                listing = listing.outerjoin(latest, true())
                name = func.lower(latest.c.inline_name, type_=String)
                key = name
                if sort is RecordListSort.CATALOGUE:
                    # Locale rules make sorting the whole catalogue about twice as slow.
                    key = (RecordCategory.catalogue_order + _flight_order() + name).collate("C")
            case RecordListSort.RECENTLY_CHANGED:
                key = _changed_at()
            case RecordListSort.ID:
                key = record_id
        order = KeysetOrder(
            sort, key, record_id, descending=sort in {RecordListSort.ID, RecordListSort.RECENTLY_CHANGED}
        )
        return listing, order

    async def catalogue_offset(self, record_id: int, *, filters: RecordListFilters) -> int | None:
        """Locate a record in catalogue order without hydrating preceding results."""
        listing, order = self._ordered_listing(await self._current(filters), RecordListSort.CATALOGUE)
        rank = func.row_number().over(order_by=(order.key.asc().nulls_last(), order.id.asc()))
        positions = listing.with_only_columns(TimelineCurrent.record_id, (rank - 1).label("offset")).subquery()
        return await self._active_session().scalar(select(positions.c.offset).where(positions.c.record_id == record_id))

    @staticmethod
    def _series() -> LateralFromClause:
        member = aliased(RecordCategory)
        return (
            select(member.id.label("series_id"))
            .where(*(getattr(member, key) == getattr(RecordCategory, key) for key in RecordCategory.SERIES_COLUMNS))
            .order_by(member.id)
            .limit(1)
            .correlate(RecordCategory)
            .lateral()
        )

    async def overview_rows(self, filters: Sequence[RecordListFilters]) -> tuple[tuple[ListedRecord, ...], ...]:
        """Resolve the shared scope and tags once, then hydrate only the first five results per row."""
        slugs = tuple(slug for row in filters for slug in row.restriction_slugs)
        selection = await self._selection(replace(filters[0], restriction_slugs=slugs))
        sections = []
        for index, row in enumerate(filters):
            listing, order = self._ordered_listing(selection.current(row), RecordListSort.CATALOGUE)
            sections.append(
                listing.with_only_columns(
                    literal(index).label("section"),
                    TimelineCurrent.record_id,
                    TimelineCurrent.outcome_id,
                    Version.id.label("version_id"),
                    RecordCategory.id.label("category_id"),
                    order.key.label("key"),
                )
                .order_by(order.key.asc().nulls_last(), order.id.asc())
                .limit(5)
            )
        selected = union_all(*sections).subquery()
        series = self._series()
        statement = (
            select(selected.c.section, selected.c.record_id, selected.c.outcome_id, Version, series.c.series_id)
            .select_from(selected)
            .join(RecordCategory, RecordCategory.id == selected.c.category_id)
            .join(series, true())
            .outerjoin(Version, Version.id == selected.c.version_id)
            .order_by(selected.c.section, selected.c.key.asc().nulls_last(), selected.c.record_id)
        )
        rows = (await self._active_session().execute(statement)).all()
        listed = await self._listed([(rid, outcome, version, sid) for _, rid, outcome, version, sid in rows])
        grouped: list[list[ListedRecord]] = [[] for _ in filters]
        for result, item in zip(rows, listed, strict=True):
            grouped[result.section].append(item)
        return tuple(tuple(items) for items in grouped)

    async def list_published_records(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordListSort = RecordListSort.ID,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
        group_by: RecordGrouping | None = None,
    ) -> RecordPage[ListedRecord]:
        """List one page of current results in display order; ties fall back to the record ID.

        Grouped listings are addressed by offset alone, and `offset // page_size` picks the page.
        """
        session = self._active_session()
        current = await self._current(filters)
        if filters.query:
            records = await PostgresSearchBackend(self._active_session).matching_titles(
                SearchRequest(filters.query, scope=SearchScope.RECORDS, lenient=True), await self.scope(filters)
            )
            current = current.where(TimelineCurrent.record_id.in_(records))
        listing, order = self._ordered_listing(current, sort)
        series = self._series()
        if group_by is not None:
            return await self._grouped_page(listing, order, group_by, series, selector.offset or 0, page_size)
        listing = listing.join(series, true())
        page = await order.page(
            session,
            listing.add_columns(series.c.series_id),
            selector,
            page_size=page_size,
            count=select(func.count()).select_from(current.subquery()),
        )
        items = await self._listed(page.items)
        if selector.offset is None:
            return RecordPage(items, page.total, page.next, page.prev)
        pages = min(-(-page.total // page_size), MAX_PAGE_OFFSET // page_size + 1)
        return RecordPage(items, page.total, page.next, page.prev, start=selector.offset, pages=pages)

    async def _grouped_page(
        self,
        listing: Select[int, int, Version],
        order: KeysetOrder,
        group_by: RecordGrouping,
        series: LateralFromClause,
        offset: int,
        page_size: int,
    ) -> RecordPage[ListedRecord]:
        """Read the page of whole groups that `offset // page_size` numbers.

        A group goes on the page its first record's position falls in, which keeps page numbers
        stable and each page within one group of `page_size` records.
        """
        session = self._active_session()
        # Hashing the series columns avoids looking up every record's series to list one page.
        group = (
            RecordCategory.id
            if group_by is RecordGrouping.CATEGORY
            else func.hash_record_extended(
                func.row(*(getattr(RecordCategory, key) for key in RecordCategory.SERIES_COLUMNS)),
                literal(0, BigInteger),
            )
        )
        criteria = case(
            {criterion.value: rank for rank, criterion in enumerate(RecordCriterion)}, value=TimelineCurrent.criterion
        )
        members = listing.with_only_columns(
            TimelineCurrent.record_id,
            TimelineCurrent.outcome_id,
            Version.id.label("version_id"),
            RecordCategory.id.label("category_id"),
            group.label("group_id"),
            order.key.label("key"),
            RecordCategory.catalogue_order.label("size"),
            (func.cardinality(RecordCategory.restriction_ids) - sql_cast(RecordCategory.trapdoor, Integer)).label(
                "restrictions"
            ),
            criteria.label("criterion"),
        ).cte("members")
        first = func.max if order.descending else func.min
        groups = (
            select(
                members.c.group_id,
                first(members.c.key).label("key"),
                func.min(members.c.category_id).label("category_id"),
                func.min(members.c.restrictions).label("restrictions"),
                func.count().label("records"),
            )
            .group_by(members.c.group_id)
            .subquery()
        )
        group_key = groups.c.key.desc() if order.descending else groups.c.key.asc()
        ordering: list[ColumnElement[Any]] = [group_key.nulls_last(), groups.c.category_id]
        if group_by is RecordGrouping.SERIES and order.name is RecordListSort.CATALOGUE:
            # A series' smallest size says little about it, and names would put the 1x1 Carpet
            # Door before the plain one. Common patterns have records at the most sizes.
            ordering = [groups.c.restrictions, groups.c.records.desc(), *ordering]
        through = func.sum(groups.c.records).over(order_by=ordering, rows=(None, 0))
        starts = select(
            groups.c.group_id,
            sql_cast(through - groups.c.records, BigInteger).label("start"),
            sql_cast(func.sum(groups.c.records).over(), BigInteger).label("total"),
        ).subquery()
        # A group bigger than a page would leave the next page empty, so pages are numbered
        # by the page-sized stretches that groups start in.
        paged = select(
            starts, (func.dense_rank().over(order_by=starts.c.start // page_size) - 1).label("page")
        ).subquery()
        numbered = select(paged, func.max(paged.c.page).over().label("last_page")).subquery()
        within_group = func.row_number().over(
            partition_by=numbered.c.start, order_by=(members.c.size, members.c.criterion, members.c.record_id)
        )
        position = (numbered.c.start + within_group - 1).label("position")
        index = offset // page_size
        # Keep the first group for totals even when the requested page is past the end.
        statement = (
            select(
                members.c.record_id,
                members.c.outcome_id,
                members.c.version_id,
                series.c.series_id,
                position,
                numbered.c.page,
                numbered.c.total,
                numbered.c.last_page,
            )
            .select_from(numbered)
            .join(members, members.c.group_id == numbered.c.group_id)
            .join(RecordCategory, RecordCategory.id == members.c.category_id)
            .join(series, true())
            .where(or_(numbered.c.page == index, numbered.c.start == 0))
            .order_by(position)
        )
        rows = (await session.execute(statement)).all()
        summary = rows[0] if rows else None
        rows = [row for row in rows if row.page == index]
        total, last_page = (summary.total, summary.last_page) if summary is not None else (0, -1)
        pages = min(last_page + 1, MAX_PAGE_OFFSET // page_size + 1)
        releases = {
            release.id: release
            for release in await session.scalars(
                select(Version).where(Version.id.in_({row.version_id for row in rows} - {None}))
            )
        }
        items = await self._listed(
            [(row.record_id, row.outcome_id, releases.get(row.version_id), row.series_id) for row in rows]
        )
        return RecordPage(
            items,
            total,
            next=PageAnchor(offset=(index + 1) * page_size) if index + 1 < pages else None,
            prev=PageAnchor(offset=(index - 1) * page_size) if index else None,
            start=rows[0].position if rows else index * page_size,
            pages=pages,
        )

    async def _listed(self, rows: Sequence[tuple[int, int, Version | None, int]]) -> tuple[ListedRecord, ...]:
        """Describe `(record ID, outcome ID, release, series ID)` rows, keeping their order.

        A publication may change the current outcome between reads, so each row is read at the
        outcome the page selected.
        """
        if not rows:
            return ()
        session = self._active_session()
        payloads = dict(
            (
                await session.execute(
                    select(TimelineOutcome.id, TimelineOutcome.payload).where(
                        TimelineOutcome.id.in_({outcome for _, outcome, _, _ in rows})
                    )
                )
            ).all()
        )
        titles = await titled_records(session, {record_id for record_id, _, _, _ in rows}, require_all=True)
        results = await describe_results(
            session,
            [(record_id, payloads[outcome], release) for record_id, outcome, release, _ in rows],
            titles=titles,
        )
        listed = []
        for result, (_, _, _, series_id) in zip(results, rows, strict=True):
            _, title = titles[result.record_id]
            category, criterion = result.category, result.criterion
            listed.append(
                ListedRecord(
                    result,
                    title.name_for_category(category, criterion, omit_criterion=True),
                    series_id,
                    title.name_for_category(category, criterion, omit_criterion=True, omit_size=True),
                )
            )
        return tuple(listed)

    async def publication_marker(self) -> tuple[int, str]:
        """Identify the visible results, categories, releases and alias targets in this database."""
        database, revision = (await self._active_session().execute(_LISTING_REVISION)).one()
        return database, revision

    async def record_category_choices(self, *, filters: RecordListFilters = ALL_RECORDS) -> RecordCategoryChoices:
        """Find structural choices without joining holders to count builds."""
        session = self._active_session()
        selection = await self._selection(filters)
        broad = replace(
            filters,
            criteria=(),
            door_opening=ANY_DOOR_OPENING,
            door_orientations=(),
            extender_directions=(),
            flight=None,
        )
        category = RecordCategory
        dimensions = (
            TimelineCurrent.criterion,
            category.build_kind,
            category.door_type,
            category.orientation,
            category.door_width,
            category.door_height,
            category.door_depth,
        )
        openings: set[tuple[tuple[int, int, int], bool]] = set()
        criteria: set[str] = set()
        orientations: set[str] = set()
        flights: set[str] = set()
        for criterion, kind, door_type, orientation, w, h, d in await session.execute(
            selection.current(broad).with_only_columns(*dimensions).group_by(*dimensions)
        ):
            opening = (w, h, d) if w is not None and h is not None and d is not None else None
            flippable = orientation in FLIPPABLE_ORIENTATIONS
            matches_opening = filters.door_opening.is_any or (
                opening is not None and filters.door_opening.contains(opening, flippable=flippable)
            )
            matches_criterion = not filters.criteria or criterion in filters.criteria
            matches_orientation = (
                (not filters.door_orientations or door_type in filters.door_orientations)
                and (not filters.extender_directions or door_type in filters.extender_directions)
                and filters.flight in (None, orientation)
            )
            if matches_opening and matches_orientation:
                criteria.add(criterion)
            if matches_opening and matches_criterion:
                # A flying machine category shares some words with extender directions.
                (flights if kind == BuildKind.FLYING_MACHINE else orientations).add(door_type)
            if opening is not None and matches_criterion and matches_orientation:
                openings.add((opening, flippable))

        suggestions = [
            expression
            for expression in SUGGESTED_OPENINGS
            if any(
                DoorOpeningFilter.parse(expression).contains(opening, flippable=flippable)
                for opening, flippable in openings
            )
        ]

        any_length = tuple(bounds for bounds in filters.measurements if bounds[0] != "length")
        lengths = (
            await session.scalars(
                selection.current(replace(filters, measurements=any_length))
                .where(category.extender_length.is_not(None))
                .with_only_columns(NotNullable(category.extender_length))
                .distinct()
            )
            if BuildKind.EXTENDER in filters.build_kinds
            else ()
        )

        attachments = [
            kind
            for kind in AttachmentKind
            if await session.scalar(
                select(selection.current(replace(filters, attachments=(*filters.attachments, kind))).exists())
            )
        ]
        return RecordCategoryChoices(
            criteria=tuple(criterion for criterion in RecordCriterion if criterion in criteria),
            series_criterion=RecordCriterion.default({RecordCriterion(criterion) for criterion in criteria}),
            openings=tuple(suggestions),
            door_orientations=tuple(door_type for door_type in DOOR_ORIENTATIONS if door_type in orientations),
            extender_directions=tuple(direction for direction in EXTENDER_DIRECTIONS if direction in orientations),
            extender_lengths=tuple(sorted(lengths)),
            flights=tuple(flight for flight in Flight if flight in flights),
            **await self._tag_options(filters, selection),
            creators=await self._creator_options(replace(filters, creator_name_ids=()), selection),
            attachments=tuple(attachments),
        )

    async def _creator_options(
        self, filters: RecordListFilters, selection: _RecordSelection
    ) -> tuple[RecordFilterOption, ...]:
        """The creator names credited on the current holders matching `filters`."""
        outcomes = selection.current(filters).with_only_columns(TimelineCurrent.outcome_id).distinct().subquery()
        creators = (
            select(CreditedNameEntry.id, CreditedNameEntry.name)
            .select_from(outcomes)
            .join(TimelineOutcomeBuild, TimelineOutcomeBuild.outcome_id == outcomes.c.outcome_id)
            .join(BuildCredit, BuildCredit.build_id == TimelineOutcomeBuild.build_id)
            .join(CreditedNameEntry, CreditedNameEntry.id == BuildCredit.name_id)
            .where(~TimelineOutcomeBuild.tied)
            .distinct()
            .order_by(CreditedNameEntry.name, CreditedNameEntry.id)
        )
        return tuple(RecordFilterOption(str(id_), name) for id_, name in await self._active_session().execute(creators))

    async def _tag_options(
        self, filters: RecordListFilters, selection: _RecordSelection
    ) -> dict[str, tuple[RecordFilterOption, ...]]:
        """The published patterns, restrictions and showcase tags the listing could be narrowed to.

        Patterns and restrictions come from the categories in the listing's scope, available when
        a matching category could still have them, or a narrower tier, beside the current choice.
        Showcase tags come from current holders' builds.
        """
        session = self._active_session()
        # Adding an alternative can bring back categories excluded by the current tag selection.
        tag_filters = filters
        if filters.tag_match is MatchMode.ANY and (filters.tag_ids or filters.tag_slugs):
            tag_filters = replace(filters, tag_ids=(), tag_slugs=())
        scope = RecordListFilters(
            build_kinds=filters.build_kinds,
            version_scope=filters.version_scope,
            statuses=filters.statuses,
            edition=filters.edition,
            version=filters.version,
        )
        implied: dict[tuple[str, int], set[int]] = defaultdict(set)
        for kind, source, target in await session.execute(
            select(TagImplication.build_kind, TagImplication.source_tag_id, TagImplication.target_tag_id)
        ):
            implied[kind, source].add(target)

        def with_implied(tags: set[tuple[str, int]]) -> set[int]:
            expanded = tags.copy()
            pending = list(tags)
            while pending:
                kind, tag_id = pending.pop()
                new = {(kind, target) for target in implied.get((kind, tag_id), ())} - expanded
                expanded |= new
                pending.extend(new)
            return {tag_id for _, tag_id in expanded}

        patterns, pattern_match = filters.pattern_match.widened(filters.pattern_slugs)
        pattern_filters = (
            replace(tag_filters, pattern_slugs=patterns, pattern_match=pattern_match)
            if filters.pattern_slugs or filters.pattern_match is SetMatchMode.EXACT
            else tag_filters
        )
        restrictions, restriction_match = filters.restriction_match.widened(filters.restriction_slugs)
        restriction_filters = (
            replace(tag_filters, restriction_slugs=restrictions, restriction_match=restriction_match)
            if filters.restriction_slugs or filters.restriction_match is SetMatchMode.EXACT
            else tag_filters
        )
        found: dict[RecordListFilters, tuple[set[int], set[int]]] = {}
        for each in (scope, pattern_filters, restriction_filters):
            if each not in found:
                types, restrictions = await self._category_tags(each, selection)
                found[each] = types, with_implied(restrictions)
        known_types, known_restrictions = found[scope]
        types = found[pattern_filters][0]
        restrictions = found[restriction_filters][1]
        outcomes = selection.current(tag_filters).with_only_columns(TimelineCurrent.outcome_id).distinct().subquery()
        showcase = set(
            await session.scalars(
                select(TagAssignment.tag_id)
                .select_from(outcomes)
                .join(TimelineOutcomeBuild, TimelineOutcomeBuild.outcome_id == outcomes.c.outcome_id)
                .join(TagAssignment, TagAssignment.build_id == TimelineOutcomeBuild.build_id)
                .where(~TimelineOutcomeBuild.tied)
                .distinct()
            )
        )

        wanted = known_types | types | known_restrictions | restrictions | showcase
        tags = (
            (
                await session.execute(
                    select(
                        TagDefinition.id,
                        TagDefinition.slug,
                        TagDefinition.display_name,
                        TagDefinition.semantic_kind,
                        TagDefinition.restriction_type,
                        TagDefinition.pattern_group,
                    )
                    .where(
                        ~TagDefinition.withdrawn,
                        TagDefinition.moderation_status == TagModerationStatus.APPROVED,
                        TagDefinition.id == any_(literal(list(wanted), type_=ARRAY(BigInteger))),
                    )
                    .order_by(*TagDefinition.choice_order())
                )
            ).all()
            if wanted
            else []
        )

        def options(role: TagSemanticKind, known: set[int], available: set[int]) -> tuple[RecordFilterOption, ...]:
            return tuple(
                RecordFilterOption(
                    tag.slug,
                    tag.display_name,
                    cast(RestrictionTypeLiteral | None, tag.restriction_type),
                    available=tag.id in available,
                    pattern_group=tag.pattern_group,
                )
                for tag in tags
                if tag.id in known and tag.semantic_kind == role
            )

        return {
            "patterns": options(TagSemanticKind.PATTERN, known_types | types, types),
            "restrictions": options(TagSemanticKind.RESTRICTION, known_restrictions | restrictions, restrictions),
            "tags": options(TagSemanticKind.SHOWCASE, showcase, showcase),
        }

    async def _category_tags(
        self, filters: RecordListFilters, selection: _RecordSelection
    ) -> tuple[set[int], set[tuple[str, int]]]:
        """The type IDs, and the restriction IDs with their build kind, of the categories matching `filters`."""
        category = RecordCategory
        # Collect the IDs in SQL, since a broad listing has tens of thousands of tag combinations.
        matching = (
            selection.current(filters)
            .with_only_columns(category.build_kind, category.pattern_ids, category.restriction_ids)
            .distinct()
            .cte()
        )
        rows = await self._active_session().execute(
            union_all(
                select(
                    true().label("is_type"), matching.c.build_kind, func.unnest(matching.c.pattern_ids).label("tag_id")
                ).distinct(),
                select(false(), matching.c.build_kind, func.unnest(matching.c.restriction_ids)).distinct(),
            )
        )
        types: set[int] = set()
        restrictions: set[tuple[str, int]] = set()
        for is_type, kind, tag_id in rows:
            if is_type:
                types.add(tag_id)
            else:
                restrictions.add((kind, tag_id))
        return types, restrictions

    async def list_holder_changes(
        self, *, filters: RecordListFilters = ALL_RECORDS, limit: int
    ) -> tuple[RecordHolderChange, ...]:
        """Return the latest holder changes of live results, newest first.

        A publication counts when the scope gains a holder that the record's previous publication
        did not have there, so a record's first publication in a scope is new. Lost holders and
        new measurements of the same holders are left out.
        """
        selection = await self._selection(filters)
        current = selection.current(filters)
        publication, earlier = TimelinePublication, aliased(TimelinePublication)
        published, previously_published = TimelinePublishedOutcome, aliased(TimelinePublishedOutcome)
        outcome, previous = aliased(TimelineOutcome), aliased(TimelineOutcome)

        def in_scope(model: type[TimelinePublishedOutcome]) -> ColumnElement[bool]:
            # The results already joined the release each record is read at.
            return (
                model.releases.is_(None)
                if selection.scope is None
                else model.releases.contains(sql_cast(Version.id, Integer))
            )

        # Walking only publications that gained a holder, newest first, lets the query stop
        # after `limit` changes. Comparing with the predecessor decides which scopes gained one.
        predecessor = (
            select(earlier.id)
            .where(
                earlier.record_id == publication.record_id,
                tuple_(earlier.published_at, earlier.id) < tuple_(publication.published_at, publication.id),
            )
            .order_by(earlier.published_at.desc(), earlier.id.desc())
            .limit(1)
            .lateral()
        )
        build_ids = literal("$.holders[*].build_id", JSONPATH)
        holder_ids = func.jsonb_path_query_array(outcome.payload, build_ids)
        previous_ids = func.coalesce(func.jsonb_path_query_array(previous.payload, build_ids), text("'[]'::jsonb"))
        listing = (
            current.with_only_columns(
                TimelineCurrent.record_id, publication.published_at, outcome.payload, previous.payload
            )
            .join(publication, and_(publication.record_id == TimelineCurrent.record_id, publication.gains_holder))
            .join(published, and_(published.publication_id == publication.id, in_scope(published)))
            .join(outcome, outcome.id == published.outcome_id)
            .outerjoin(predecessor, true())
            .outerjoin(
                previously_published,
                and_(previously_published.publication_id == predecessor.c.id, in_scope(previously_published)),
            )
            .outerjoin(previous, previous.id == previously_published.outcome_id)
            .where(func.jsonb_array_length(holder_ids) > 0, not_(previous_ids.op("@>")(holder_ids)))
            .order_by(publication.published_at.desc(), TimelineCurrent.record_id)
            .limit(limit)
        )
        rows = (await self._active_session().execute(listing)).all()
        titles = await titled_records(self._active_session(), {row[0] for row in rows}, require_all=True)
        result: list[RecordHolderChange] = []
        for record_id, published_at, payload, previous_payload in rows:
            record, title = titles[record_id]
            category = record.category.identity
            now = RecordResult.from_payload(payload)
            before = RecordResult.from_payload(previous_payload or {})
            result.append(
                RecordHolderChange(
                    record_id=record_id,
                    catalogue_name=title.name_for_category(category, record.criterion),
                    criterion=RecordCriterion(record.criterion),
                    build_kind=category.kind,
                    edition=category.edition,
                    published_at=published_at.to_stdlib(),
                    holder_build_ids=now.ranking.holder_ids,
                    previous_holder_build_ids=before.ranking.holder_ids,
                    metrics=now.metrics(category.kind),
                    previous_metrics=before.metrics(category.kind),
                )
            )
        return tuple(result)

    async def scope(self, filters: RecordListFilters) -> frozenset[int] | None:
        """Resolve a release ID or number, an edition-specific alias, or the all-time scope."""
        key = filters.version if filters.version is not None else filters.version_scope
        if key == RecordVersionShortcut.ALL_TIME:
            return None
        if RELEASE_KEY.fullmatch(key):
            return frozenset({int(key)})
        if "." in key:
            releases = select(Version.id).where(Version.numbered(key, filters.edition))
            return frozenset(await self._active_session().scalars(releases))
        aliases = select(RecordVersionAlias.version_id).where(
            RecordVersionAlias.name == key, RecordVersionAlias.version_id.is_not(None)
        )
        if filters.edition is not None:
            aliases = aliases.where(RecordVersionAlias.edition == filters.edition)
        return frozenset(cast(int, version) for version in await self._active_session().scalars(aliases))

    async def _selection(self, filters: RecordListFilters) -> _RecordSelection:
        return await _RecordSelection.resolve(self._active_session(), await self.scope(filters), filters)

    async def _current(self, filters: RecordListFilters) -> Select[int, Version | None]:
        return (await self._selection(filters)).current(filters)


@dataclass(frozen=True, slots=True)
class _RecordSelection:
    """Resolve release aliases and tags once for a listing and its widened filter choices."""

    scope: frozenset[int] | None
    by_slug: dict[str, int]
    kinds: dict[int, TagSemanticKind]
    trapdoor_id: int | None

    @classmethod
    async def resolve(
        cls, session: AsyncSession, scope: frozenset[int] | None, filters: RecordListFilters
    ) -> _RecordSelection:
        slugs = set(filters.tag_slugs + filters.pattern_slugs + filters.restriction_slugs)
        by_slug: dict[str, int] = {}
        kinds: dict[int, TagSemanticKind] = {}
        if slugs:
            rows = await session.execute(
                select(TagSlug.slug, TagDefinition.id, TagDefinition.semantic_kind)
                .join(TagDefinition, TagDefinition.id == TagSlug.tag_id)
                .where(TagSlug.slug.in_(slugs))
            )
            for slug, tag_id, kind in rows:
                by_slug[slug] = tag_id
                kinds[tag_id] = kind
        if ids := set(filters.tag_ids) - kinds.keys():
            rows_by_id = await session.execute(
                select(TagDefinition.id, TagDefinition.semantic_kind).where(TagDefinition.id.in_(ids))
            )
            kinds.update(rows_by_id.all())
        return cls(scope, by_slug, kinds, await session.scalar(TagDefinition.trapdoor_id()))

    def current(self, filters: RecordListFilters) -> Select[int, Version | None]:
        """Select current results for the original filters or a subset of them."""
        statement = current_rows(self.scope)
        current, category = TimelineCurrent, RecordCategory
        if filters.record_ids:
            statement = statement.where(current.record_id.in_(filters.record_ids))
        if filters.edition is not None:
            statement = statement.where(category.edition == filters.edition)
        if filters.build_kinds:
            statement = statement.where(category.build_kind.in_(filters.build_kinds))
        if filters.criteria:
            statement = statement.where(current.criterion.in_(filters.criteria))
        statement = statement.where(
            *door_opening_conditions(
                filters.door_opening,
                category.door_width,
                category.door_height,
                category.door_depth,
                flippable=category.orientation.in_(FLIPPABLE_ORIENTATIONS),
            )
        )
        if len(statuses := set(filters.statuses)) == 1:
            has_gaps = (
                select(TimelineOutcome.id)
                .where(
                    TimelineOutcome.id == current.outcome_id,
                    func.coalesce(func.jsonb_array_length(TimelineOutcome.payload["gaps"]), 0) > 0,
                )
                .correlate(current)
                .exists()
            )
            statement = statement.where(has_gaps if RecordStatus.UNRESOLVED in statuses else not_(has_gaps))
        kinds = self._tag_kinds(filters.tag_ids, filters.tag_slugs, partial=filters.tag_match is MatchMode.ANY)
        if kinds is None or ((filters.tag_ids or filters.tag_slugs) and not kinds):
            # A slug names at most one tag, so an unknown slug matches nothing.
            return statement.where(false())
        tag_conditions = []
        for tag_id, kind in kinds.items():
            if kind is TagSemanticKind.SHOWCASE:
                tag_conditions.append(_holder_has_tag(tag_id))
            else:
                tag_conditions.append(_category_meets([tag_id], category.pattern_ids, category.restriction_ids))
        for group in filters.tag_match.groups(tuple(tag_conditions)):
            statement = statement.where(or_(*group))
        for column, role, slugs, mode in (
            (category.pattern_ids, TagSemanticKind.PATTERN, filters.pattern_slugs, filters.pattern_match),
            (
                category.restriction_ids,
                TagSemanticKind.RESTRICTION,
                filters.restriction_slugs,
                filters.restriction_match,
            ),
        ):
            if not slugs and mode is not SetMatchMode.EXACT:
                continue
            kinds = self._tag_kinds((), slugs, partial=mode is SetMatchMode.ANY)
            if kinds is None:
                return statement.where(false())
            ids = [tag_id for tag_id, kind in kinds.items() if kind is role]
            if (slugs and not ids) or (mode is not SetMatchMode.ANY and len(ids) != len(kinds)):
                return statement.where(false())
            if role is TagSemanticKind.RESTRICTION and mode is SetMatchMode.EXACT and self.trapdoor_id not in ids:
                # A trapdoor's restriction is its door type, so it doesn't count as one left unchosen.
                statement = statement.where(
                    column.contains(ids),
                    func.cardinality(column) - sql_cast(category.trapdoor, Integer) == len(set(ids)),
                )
                continue
            statement = statement.where(
                *_category_tag_set(column, ids, mode, implied=role is TagSemanticKind.RESTRICTION)
            )
            if role is TagSemanticKind.PATTERN and mode is SetMatchMode.EXACT:
                statement = statement.where(func.cardinality(category.pattern_names) == 0)
        if filters.measurements or filters.attachments:
            holder = (
                select(TimelineOutcomeBuild.build_id)
                .join(Build, Build.id == TimelineOutcomeBuild.build_id)
                .where(
                    TimelineOutcomeBuild.outcome_id == current.outcome_id,
                    ~TimelineOutcomeBuild.tied,
                    Build.submission_status == BuildStatus.APPROVED,
                    *has_attachments(filters.attachments),
                )
                .correlate(current, category)
            )
            if any(name in MOVEMENT_MEASUREMENTS for name, _, _ in filters.measurements):
                # The bounds are on how the holder flies in this category, which its record shows.
                holder = holder.where(
                    or_(
                        *(
                            and_(
                                category.orientation == flight.value,
                                best_movement("speed", flight, filters.measurements).is_not(None),
                            )
                            for flight in Flight
                        )
                    )
                )
            statement = statement.where(filter_measurements(holder, filters.measurements).exists())
        if filters.creator_name_ids:
            statement = statement.where(_holder_has_creators(filters.creator_name_ids, filters.creator_match))
        if filters.flight is not None:
            statement = statement.where(
                category.build_kind == BuildKind.FLYING_MACHINE, category.orientation == filters.flight.value
            )
        if filters.door_orientations:
            statement = statement.where(category.door_type.in_(filters.door_orientations))
        if filters.extender_directions:
            statement = statement.where(
                category.build_kind == BuildKind.EXTENDER, category.orientation.in_(filters.extender_directions)
            )
        return statement

    def _tag_kinds(
        self, tag_ids: Sequence[int], slugs: Sequence[str], *, partial: bool = False
    ) -> dict[int, TagSemanticKind] | None:
        """Each tag named by ID or current or former slug, with its kind.

        Unknown tags are dropped when `partial`; otherwise any unknown tag returns None.
        """
        if not tag_ids and not slugs:
            return {}
        if not partial and (set(slugs) - self.by_slug.keys() or set(tag_ids) - self.kinds.keys()):
            return None
        wanted = [*tag_ids, *(self.by_slug[slug] for slug in slugs if slug in self.by_slug)]
        return {tag_id: self.kinds[tag_id] for tag_id in wanted if tag_id in self.kinds}


def _holder_has_creators(names: Sequence[int], mode: SetMatchMode) -> ColumnElement[bool]:
    """Compare the selection with credits on a single current holder build."""
    holder = (
        select(TimelineOutcomeBuild.build_id)
        .where(TimelineOutcomeBuild.outcome_id == TimelineCurrent.outcome_id, ~TimelineOutcomeBuild.tied)
        .correlate(TimelineCurrent)
    )
    credit = (
        select(BuildCredit.id)
        .where(BuildCredit.build_id == TimelineOutcomeBuild.build_id)
        .correlate(TimelineOutcomeBuild)
    )
    if mode is SetMatchMode.ANY:
        holder = holder.where(credit.where(BuildCredit.name_id.in_(names)).exists())
    else:
        for name in names:
            holder = holder.where(credit.where(BuildCredit.name_id == name).exists())
        if mode is SetMatchMode.EXACT:
            extra = or_(BuildCredit.name_id.is_(None), BuildCredit.name_id.not_in(names))
            holder = holder.where(~credit.where(extra).exists())
    return holder.exists()


def _category_meets(tag_ids: list[int], *columns: InstrumentedAttribute[list[int]]) -> ColumnElement[bool]:
    """Whether one of a category's tag arrays has one of `tag_ids` or a tag that implies one on its build kind."""
    met = TagImplication.met_by(select(TagDefinition.id).where(TagDefinition.id.in_(tag_ids)))

    def meets(kind: BuildKind) -> ColumnElement[bool]:
        # An array for each kind is read once, where a join would repeat for every category.
        tags = func.array(
            select(met.c.tag_id).where(met.c.build_kind == kind).scalar_subquery(), type_=ARRAY(BigInteger)
        )
        return and_(RecordCategory.build_kind == kind, or_(*(column.overlap(tags) for column in columns)))

    return or_(*(meets(kind) for kind in RECORD_KINDS))


def _category_tag_set(
    column: InstrumentedAttribute[list[int]], ids: list[int], match: SetMatchMode, *, implied: bool
) -> list[ColumnElement[bool]]:
    """Compare tag `ids` with a category tag array, its patterns or its restrictions.

    With `implied`, ANY and ALL also accept a tag that implies a chosen one, such as a stronger
    restriction tier. EXACT compares the array as stored, so with no IDs it keeps empty arrays.
    """

    def has(chosen: list[int]) -> ColumnElement[bool]:
        return _category_meets(chosen, column) if implied else column.overlap(chosen)

    if match is SetMatchMode.ANY:
        return [has(ids)]
    if match is SetMatchMode.ALL:
        return [has([tag_id]) for tag_id in ids]
    return [column.contains(ids), column.contained_by(ids)]


def _holder_has_tag(tag_id: int) -> ColumnElement[bool]:
    """Whether a holder's build of the correlated current result carries `tag_id` or a tag that implies it."""
    return (
        select(TimelineOutcomeBuild.build_id)
        .join(Build, Build.id == TimelineOutcomeBuild.build_id)
        .join(TagAssignment, TagAssignment.build_id == Build.id)
        .where(
            TimelineOutcomeBuild.outcome_id == TimelineCurrent.outcome_id,
            ~TimelineOutcomeBuild.tied,
            Build.submission_status == BuildStatus.APPROVED,
            TagImplication.meets(
                select(TagDefinition.id).where(TagDefinition.id == tag_id), TagAssignment.tag_id, Build.category
            ),
        )
        .correlate(TimelineCurrent)
        .exists()
    )


def _flight_order() -> ColumnElement[str]:
    """Where a flying machine category goes among its peers, or nothing for other kinds."""
    places = [(RecordCategory.orientation == flight.value, str(place)) for place, flight in enumerate(Flight)]
    return case((RecordCategory.build_kind != BuildKind.FLYING_MACHINE, ""), *places, else_="")


def _changed_at() -> ScalarSelect[Instant]:
    """When Squid last published a change to the correlated current row's record."""
    return (
        select(func.max(TimelinePublication.published_at))
        .where(TimelinePublication.record_id == TimelineCurrent.record_id)
        .correlate(TimelineCurrent)
        .scalar_subquery()
    )
