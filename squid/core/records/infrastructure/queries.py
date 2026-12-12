"""Public queries over published record standings."""

from collections import OrderedDict, defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, ClassVar, cast, get_args

from sqlalchemy import (
    BigInteger,
    ColumnElement,
    Integer,
    Select,
    String,
    and_,
    any_,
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
)
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.postgresql import ARRAY, JSONPATH
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased
from sqlalchemy.sql.selectable import ScalarSelect
from whenever import Instant

from squid.core.accounts.models import CreatorAlias
from squid.core.builds.application.queries import BuildRecordSummary
from squid.core.builds.domain import (
    ANY_DOOR_OPENING,
    DOOR_ORIENTATION_NAMES,
    EXTENDER_DIRECTIONS,
    FLIPPABLE_ORIENTATIONS,
    BuildStatus,
    DoorOpeningFilter,
    RestrictionTypeLiteral,
)
from squid.core.builds.domain.opening_filter import suggested_openings
from squid.core.builds.infrastructure.listing import door_opening_conditions, filter_measurements
from squid.core.builds.models import Build, BuildCredit
from squid.core.filters import MatchMode, SetMatchMode
from squid.core.pagination import FIRST_PAGE, Page, PageSelector, offset_page
from squid.core.persistence.paging import KeysetOrder
from squid.core.records.application.metrics import holder_metrics
from squid.core.records.application.read_models import (
    ALL_RECORDS,
    DoorOpeningSize,
    GroupedStanding,
    RecordCategoryChoices,
    RecordCategorySort,
    RecordCriterionTab,
    RecordEditionReleases,
    RecordFilterOption,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
    RecordReleaseAlias,
    ReleaseRun,
)
from squid.core.records.application.standings import RecordStatus, StandingOutcome, TitleStanding
from squid.core.records.domain import BuildKind, RecordCriterion, RecordVersionShortcut
from squid.core.records.domain.build_records import BuildRecords
from squid.core.records.domain.categories import DoorShape
from squid.core.records.domain.models import RELEASE_KEY, RecordRelease
from squid.core.records.infrastructure import reads
from squid.core.records.infrastructure.reads import (
    current_rows,
    describe_standings,
    release_runs,
    title_criteria,
    title_definitions,
    title_standing,
)
from squid.core.records.models import RecordDefinition, RecordRecomputeQueueItem, RecordVersionAlias
from squid.core.records.timeline_models import (
    RecordCategory,
    TimelineCurrent,
    TimelineOutcome,
    TimelineOutcomeBuild,
    TimelinePublication,
    TimelinePublishedOutcome,
)
from squid.core.search.domain import SearchRequest, SearchScope
from squid.core.search.infrastructure.repository import PostgresSearchBackend
from squid.core.tags.domain import TagModerationStatus, TagSemanticKind
from squid.core.tags.models import TagAssignment, TagDefinition, TagRelation, TagSlug
from squid.core.versions.domain import Edition
from squid.core.versions.models import Version

# The source revisions change in the same transaction as the rows they describe.
_LISTING_REVISION = text("""
    SELECT (SELECT oid FROM pg_database WHERE datname = current_database()),
           string_agg(revision::text, ',' ORDER BY source) FROM record_listing_revisions
""")


class PostgresRecordQueries:
    """Public reads of published standings: listings, series, filter choices and holder changes."""

    # Every records listing asks which releases have standings, and answering means scanning
    # every current row, so each process keeps the last answer until the rows change.
    _covered_releases: ClassVar[tuple[tuple[Any, ...], frozenset[int]] | None] = None

    _criteria: ClassVar[OrderedDict[tuple[Any, ...], tuple[RecordCriterion, ...]]] = OrderedDict()

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def list_releases(self) -> tuple[RecordEditionReleases, ...]:
        """List each edition's aliases and the releases with current standings."""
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
            )
            for edition in get_args(Edition)
        )

    async def _covered_release_ids(self) -> frozenset[int]:
        """The IDs of releases with current standings in their edition."""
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

    async def get_title_standing(
        self, title_id: int, version: str, *, at: datetime | None = None, as_published_at: datetime | None = None
    ) -> TitleStanding | None:
        return await title_standing(
            self._active_session(), title_id=title_id, version=version, at=at, as_published_at=as_published_at
        )

    async def list_release_runs(self, title_id: int) -> tuple[ReleaseRun, ...]:
        return await release_runs(self._active_session(), title_id)

    async def list_title_criteria(self, title_id: int) -> tuple[RecordCriterionTab, ...]:
        return await title_criteria(self._active_session(), title_id)

    async def tag_slugs(self, tag_ids: Collection[int]) -> Mapping[int, str]:
        rows = await self._active_session().execute(
            select(TagDefinition.id, TagDefinition.slug).where(TagDefinition.id.in_(tag_ids))
        )
        return {tag_id: slug for tag_id, slug in rows}

    async def refresh_pending(self, kind: BuildKind) -> bool:
        return bool(
            await self._active_session().scalar(select(exists().where(RecordRecomputeQueueItem.build_kind == kind)))
        )

    async def build_titles(self, build_ids: Collection[int]) -> dict[int, BuildRecords]:
        return await reads.build_titles(self._active_session(), await self._approved(build_ids))

    async def build_title_counts(self, build_ids: Collection[int]) -> dict[int, BuildRecordSummary]:
        return await reads.build_title_counts(self._active_session(), await self._approved(build_ids))

    async def _approved(self, build_ids: Collection[int]) -> list[int]:
        # A build withdrawn after holding a title keeps its outcomes but shows no titles.
        if not build_ids:
            return []
        approved = select(Build.id).where(Build.id.in_(build_ids), Build.submission_status == BuildStatus.APPROVED)
        return list(await self._active_session().scalars(approved))

    async def pattern_holders(self, tag_ids: Sequence[int]) -> dict[int, list[int]]:
        holders: dict[int, list[int]] = defaultdict(list)
        patterns = TagRelation.subtype_pairs(select(TagDefinition.id).where(TagDefinition.id.in_(tag_ids)))
        rows = await self._active_session().execute(
            select(patterns.c.ancestor_id, Build.id)
            .select_from(RecordCategory)
            .join(patterns, RecordCategory.has_tag(patterns.c.tag_id))
            .join(TimelineCurrent, TimelineCurrent.category_id == RecordCategory.id)
            .join(TimelineOutcomeBuild, TimelineOutcomeBuild.outcome_id == TimelineCurrent.outcome_id)
            .join(Build, Build.id == TimelineOutcomeBuild.build_id)
            .where(
                TimelineCurrent.releases.is_(None),
                ~TimelineOutcomeBuild.tied,
                Build.submission_status == BuildStatus.APPROVED,
            )
            .distinct()
            .order_by(patterns.c.ancestor_id, Build.id.desc())
        )
        for tag_id, build_id in rows:
            holders[tag_id].append(build_id)
        return holders

    @staticmethod
    def _ordered_listing(
        current: Select[int, Version | None], sort: RecordListSort
    ) -> tuple[Select[int, int, Version], KeysetOrder]:
        listing = current.with_only_columns(TimelineCurrent.title_id, TimelineCurrent.outcome_id, Version)
        title_id = TimelineCurrent.title_id
        match sort:
            case RecordListSort.CATEGORY | RecordListSort.TITLE:
                # Read only the ordering columns from the wording history.
                eligible = current.with_only_columns(title_id)
                latest = (
                    select(RecordDefinition.record_id, func.max(RecordDefinition.id).label("id"))
                    .where(RecordDefinition.record_id.in_(eligible.correlate(None)))
                    .group_by(RecordDefinition.record_id)
                    .subquery()
                )
                listing = listing.outerjoin(latest, latest.c.record_id == title_id).outerjoin(
                    RecordDefinition, RecordDefinition.id == latest.c.id
                )
                name = func.lower(RecordDefinition.inline_name, type_=String)
                key = RecordCategory.catalogue_order + name if sort is RecordListSort.CATEGORY else name
            case RecordListSort.RECENTLY_CHANGED:
                key = _changed_at()
            case RecordListSort.ID:
                key = title_id
        order = KeysetOrder(
            sort, key, title_id, descending=sort in {RecordListSort.ID, RecordListSort.RECENTLY_CHANGED}
        )
        return listing, order

    async def catalogue_offset(self, title_id: int, *, filters: RecordListFilters) -> int | None:
        """Locate a record in catalogue order without hydrating preceding standings."""
        listing, order = self._ordered_listing(await self._current(filters), RecordListSort.CATEGORY)
        rank = func.row_number().over(order_by=(order.key.asc().nulls_last(), order.id.asc()))
        positions = listing.with_only_columns(TimelineCurrent.title_id, (rank - 1).label("offset")).subquery()
        return await self._active_session().scalar(select(positions.c.offset).where(positions.c.title_id == title_id))

    async def list_published_records(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordListSort = RecordListSort.ID,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
    ) -> Page[TitleStanding]:
        """List one page of current standings in display order; ties fall back to the title ID."""
        session = self._active_session()
        current = await self._current(filters)
        total = await session.scalar(select(func.count()).select_from(current.subquery())) or 0
        listing, order = self._ordered_listing(current, sort)
        page = await order.page(session, listing, selector, page_size=page_size, total=total)
        if not page.items:
            return page
        # A publication may change the current outcome between reads. Hydrate the
        # title/outcome pairs selected by the page, including its original release.
        rows = await session.execute(
            select(TimelineOutcome.id, TimelineOutcome.payload).where(
                TimelineOutcome.id.in_({outcome for _, outcome, _ in page.items})
            )
        )
        outcomes = dict(rows.all())
        standings = [(title, outcomes[outcome], version) for title, outcome, version in page.items]
        return replace(page, items=await describe_standings(session, standings))

    async def count_published_records(self, *, filters: RecordListFilters = ALL_RECORDS) -> int:
        """Count current standings."""
        listing = (await self._current(filters)).subquery()
        return await self._active_session().scalar(select(func.count()).select_from(listing)) or 0

    async def list_record_categories(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
    ) -> Page[tuple[GroupedStanding, ...]]:
        """List one offset-addressed page of categories, each as its current standings in criterion order."""
        session = self._active_session()
        key = RecordCategory.id
        selection = await self._selection(filters)
        current = selection.current(filters)
        match = await self._search_match(filters.query) if filters.query else None
        if match is not None:
            current = current.where(match)
        listing = current.with_only_columns(key).group_by(key)
        order = RecordCategory.catalogue_order
        if sort is RecordCategorySort.RECENTLY_CHANGED:
            order = func.max(_changed_at()).desc().nulls_last()
        offset = selector.offset or 0
        page = (
            await session.execute(
                listing.add_columns(
                    func.count().over(),
                    func.array_agg(TimelineCurrent.title_id) if match is not None else literal(None),
                )
                .order_by(order, key)
                .offset(offset)
                .limit(page_size)
            )
        ).all()
        if not page:
            total = await session.scalar(select(func.count()).select_from(listing.subquery())) if offset else 0
            return offset_page((), offset=offset, page_size=page_size, total=total or 0)
        ids = [category_id for category_id, _, _ in page]
        total = page[0][1]
        by_id = await self._grouped(ids, filters, selection)
        if match is not None:
            for category_id, _, matches in page:
                by_id[category_id] = [
                    replace(record, search_match=record.standing.title_id in matches) for record in by_id[category_id]
                ]
        items = tuple(tuple(by_id[id_]) for id_ in ids if by_id[id_])
        return offset_page(items, offset=offset, page_size=page_size, total=total)

    async def list_record_series(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
    ) -> Page[tuple[int, tuple[GroupedStanding, ...]]]:
        """List one offset-addressed page of series, each as its ID and its categories' standings by size.

        A series is the categories that differ only in door opening or extender length, and its
        ID is its lowest category ID among the listed ones. Catalogue order puts fewer
        restrictions first, then larger series; within a series, smaller sizes come first.
        Pass one criterion in `filters`, since a series compares one measurement.
        """
        session = self._active_session()
        category = RecordCategory
        selection = await self._selection(filters)
        current = selection.current(filters)
        if filters.query:
            current = current.where(await self._search_match(filters.query))
        categories = current.with_only_columns(
            category.id.label("category_id"),
            category.catalogue_order,
            func.cardinality(category.restriction_ids).label("restrictions"),
            func.min(category.id).over(partition_by=category.series()).label("series"),
        ).group_by(category.id)
        if sort is RecordCategorySort.RECENTLY_CHANGED:
            categories = categories.add_columns(func.max(_changed_at()).label("changed_at"))
        members = categories.subquery()
        series = select(
            members.c.series,
            func.array_agg(members.c.category_id).aggregate_order_by(members.c.catalogue_order, members.c.category_id),
            func.count().over(),
        ).group_by(members.c.series)
        order = (
            (func.min(members.c.restrictions), func.count().desc())
            if sort is RecordCategorySort.CATALOGUE
            else (func.max(members.c.changed_at).desc().nulls_last(),)
        )
        offset = selector.offset or 0
        page = (await session.execute(series.order_by(*order, members.c.series).offset(offset).limit(page_size))).all()
        if not page:
            total = await session.scalar(select(func.count(members.c.series.distinct()))) if offset else 0
            return offset_page((), offset=offset, page_size=page_size, total=total or 0)
        by_category = await self._grouped([id_ for _, ids, _ in page for id_ in ids], filters, selection)
        items = tuple(
            (series_id, standings)
            for series_id, ids, _ in page
            if (standings := tuple(record for id_ in ids for record in by_category[id_]))
        )
        return offset_page(items, offset=offset, page_size=page_size, total=page[0][2])

    async def _search_match(self, query: str) -> ColumnElement[bool]:
        keys = await PostgresSearchBackend(self._active_session).matching_keys(
            SearchRequest(query, scope=SearchScope.RECORDS)
        )
        key = func.concat(
            "record:", TimelineCurrent.title_id, func.coalesce(literal("@") + sql_cast(Version.id, String), "")
        )
        return key.in_(keys)

    async def _grouped(
        self, category_ids: Sequence[int], filters: RecordListFilters, selection: _RecordSelection
    ) -> dict[int, list[GroupedStanding]]:
        """Load the current standings in `category_ids` that match `filters`, in criterion order."""
        session = self._active_session()
        current = selection.current(replace(filters, door_opening=ANY_DOOR_OPENING))
        listing = (
            current.join(TimelineOutcome, TimelineOutcome.id == TimelineCurrent.outcome_id)
            .where(TimelineCurrent.category_id.in_(category_ids))
            .with_only_columns(TimelineCurrent.title_id, TimelineOutcome.payload, Version)
        )
        rows = (await session.execute(listing)).all()
        definitions = await title_definitions(session, {title_id for title_id, _, _ in rows}, require_all=True)
        standings = await describe_standings(session, rows, definitions=definitions)
        criteria = list(RecordCriterion)
        by_id: dict[int, list[GroupedStanding]] = defaultdict(list)
        for standing in sorted(standings, key=lambda standing: criteria.index(standing.criterion)):
            _, definition = definitions[standing.title_id]
            category, criterion = standing.category, standing.criterion
            opening = category.shape.opening if isinstance(category.shape, DoorShape) else None
            by_id[standing.category_id].append(
                GroupedStanding(
                    standing,
                    definition.name_for_category(category, criterion, omit_criterion=True),
                    definition.name_for_category(category, criterion, omit_criterion=True, omit_size=True),
                    DoorOpeningSize(*opening) if opening else None,
                )
            )
        return by_id

    async def record_criteria(self, *, filters: RecordListFilters = ALL_RECORDS) -> tuple[RecordCriterion, ...]:
        """The criteria a listing could show, ignoring its criterion filter, in criterion order."""
        session = self._active_session()
        filters = replace(filters, criteria=(), query="")
        scope = await self._scope(filters)
        # Record-holding build measurements, tags and credits can change independently of record publication.
        key = None
        if not (
            filters.statuses
            or filters.measurements
            or filters.tag_ids
            or filters.tag_slugs
            or filters.pattern_slugs
            or filters.creator_name_ids
        ):
            revision = await self.publication_marker()
            key = (revision, filters, scope)
            if key in self._criteria:
                self._criteria.move_to_end(key)
                return self._criteria[key]
        selection = await _RecordSelection.resolve(session, scope, filters)
        listing = selection.current(filters).with_only_columns(TimelineCurrent.criterion)
        found = set(await session.scalars(listing.distinct()))
        criteria = tuple(criterion for criterion in RecordCriterion if criterion in found)
        if key is not None and await self.publication_marker() == key[0]:
            self._criteria[key] = criteria
            if len(self._criteria) > 512:
                self._criteria.popitem(last=False)
        return criteria

    async def publication_marker(self) -> tuple[int, str]:
        """Identify the visible standings, categories, releases and alias targets in this database."""
        database, revision = (await self._active_session().execute(_LISTING_REVISION)).one()
        return database, revision

    async def record_category_choices(self, *, filters: RecordListFilters = ALL_RECORDS) -> RecordCategoryChoices:
        """Find structural choices without joining holders to count builds."""
        session = self._active_session()
        selection = await self._selection(filters)
        broad = replace(
            filters, criteria=(), door_opening=ANY_DOOR_OPENING, door_orientations=(), extender_directions=()
        )
        category = RecordCategory
        dimensions = (
            TimelineCurrent.criterion,
            category.orientation,
            category.door_width,
            category.door_height,
            category.door_depth,
        )
        sizes: dict[tuple[int, int, bool], int] = defaultdict(int)
        openings: set[tuple[int, int, int, bool]] = set()
        criteria: set[str] = set()
        orientations: set[str] = set()
        for criterion, door_type, w, h, d, frequency in await session.execute(
            selection.current(broad).with_only_columns(*dimensions, func.count()).group_by(*dimensions)
        ):
            opening = (w, h, d) if w is not None and h is not None and d is not None else None
            flippable = door_type in FLIPPABLE_ORIENTATIONS
            matches_opening = filters.door_opening.is_any or (
                opening is not None and filters.door_opening.contains(opening, flippable=flippable)
            )
            matches_criterion = not filters.criteria or criterion in filters.criteria
            matches_orientation = (not filters.door_orientations or door_type in filters.door_orientations) and (
                not filters.extender_directions or door_type in filters.extender_directions
            )
            if matches_opening and matches_orientation:
                criteria.add(criterion)
            if matches_opening and matches_criterion:
                orientations.add(door_type)
            if opening is not None and matches_criterion and matches_orientation:
                w, h, d = opening
                sizes[w, h, flippable] += frequency
                openings.add((w, h, d, flippable))

        suggestions = []
        if openings:
            for expression in suggested_openings(dict(sorted(sizes.items()))):
                predicate = DoorOpeningFilter.parse(expression)
                if any(predicate.contains((w, h, d), flippable=flippable) for w, h, d, flippable in openings):
                    suggestions.append(expression)

        return RecordCategoryChoices(
            criteria=tuple(criterion for criterion in RecordCriterion if criterion in criteria),
            openings=tuple(suggestions),
            door_orientations=tuple(door_type for door_type in DOOR_ORIENTATION_NAMES if door_type in orientations),
            extender_directions=tuple(direction for direction in EXTENDER_DIRECTIONS if direction in orientations),
            **await self._tag_options(filters, selection),
            creators=await self._creator_options(replace(filters, creator_name_ids=()), selection),
        )

    async def _creator_options(
        self, filters: RecordListFilters, selection: _RecordSelection
    ) -> tuple[RecordFilterOption, ...]:
        """The creator names credited on the current holders matching `filters`."""
        outcomes = selection.current(filters).with_only_columns(TimelineCurrent.outcome_id).distinct().subquery()
        creators = (
            select(CreatorAlias.id, CreatorAlias.name)
            .select_from(outcomes)
            .join(TimelineOutcomeBuild, TimelineOutcomeBuild.outcome_id == outcomes.c.outcome_id)
            .join(BuildCredit, BuildCredit.build_id == TimelineOutcomeBuild.build_id)
            .join(CreatorAlias, CreatorAlias.id == BuildCredit.alias_id)
            .where(~TimelineOutcomeBuild.tied)
            .distinct()
            .order_by(CreatorAlias.name, CreatorAlias.id)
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
        parents: dict[int, set[int]] = defaultdict(set)
        for child, parent in await session.execute(
            select(TagRelation.source_tag_id, TagRelation.target_tag_id).where(TagRelation.relation_kind == "is_a")
        ):
            parents[child].add(parent)

        def with_broader(ids: set[int]) -> set[int]:
            expanded = ids.copy()
            pending = list(ids)
            while pending:
                for parent in parents.get(pending.pop(), ()):
                    if parent not in expanded:
                        expanded.add(parent)
                        pending.append(parent)
            return expanded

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
                found[each] = types, with_broader(restrictions)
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
            sorted(
                await session.execute(
                    select(
                        TagDefinition.id,
                        TagDefinition.slug,
                        TagDefinition.display_name,
                        TagDefinition.semantic_kind,
                        TagDefinition.restriction_type,
                    ).where(
                        ~TagDefinition.withdrawn,
                        TagDefinition.moderation_status == TagModerationStatus.APPROVED,
                        TagDefinition.id == any_(literal(list(wanted), type_=ARRAY(BigInteger))),
                    )
                ),
                key=lambda row: (row.display_name, row.id),
            )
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
    ) -> tuple[set[int], set[int]]:
        """The type and restriction IDs of the categories matching `filters`."""
        types: set[int] = set()
        restrictions: set[int] = set()
        rows = selection.current(filters).with_only_columns(RecordCategory.type_ids, RecordCategory.restriction_ids)
        for type_ids, restriction_ids in await self._active_session().execute(rows.distinct()):
            types.update(type_ids)
            restrictions.update(restriction_ids)
        return types, restrictions

    async def list_holder_changes(
        self, *, filters: RecordListFilters = ALL_RECORDS, limit: int
    ) -> tuple[RecordHolderChange, ...]:
        """Return the latest holder changes of live standings, newest first.

        A publication counts when the scope gains a holder that the title's previous publication
        did not have there, so a title's first publication in a scope is new. Lost holders and
        new measurements of the same holders are left out.
        """
        selection = await self._selection(filters)
        current = selection.current(filters)
        publication, earlier = TimelinePublication, aliased(TimelinePublication)
        published, previously_published = TimelinePublishedOutcome, aliased(TimelinePublishedOutcome)
        outcome, previous = aliased(TimelineOutcome), aliased(TimelineOutcome)

        def in_scope(model: type[TimelinePublishedOutcome]) -> ColumnElement[bool]:
            # The standings already joined the release each title is read at.
            return (
                model.releases.is_(None)
                if selection.scope is None
                else model.releases.contains(sql_cast(Version.id, Integer))
            )

        # Walking publications newest first and looking up each one's predecessor lets the
        # query stop after `limit` changes instead of comparing every publication ever made.
        predecessor = (
            select(earlier.id)
            .where(
                earlier.title_id == publication.title_id,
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
                TimelineCurrent.title_id, publication.published_at, outcome.payload, previous.payload
            )
            .join(publication, publication.title_id == TimelineCurrent.title_id)
            .join(published, and_(published.publication_id == publication.id, in_scope(published)))
            .join(outcome, outcome.id == published.outcome_id)
            .outerjoin(predecessor, true())
            .outerjoin(
                previously_published,
                and_(previously_published.publication_id == predecessor.c.id, in_scope(previously_published)),
            )
            .outerjoin(previous, previous.id == previously_published.outcome_id)
            .where(func.jsonb_array_length(holder_ids) > 0, not_(previous_ids.op("@>")(holder_ids)))
            .order_by(publication.published_at.desc(), TimelineCurrent.title_id)
            .limit(limit)
        )
        rows = (await self._active_session().execute(listing)).all()
        definitions = await title_definitions(self._active_session(), {row[0] for row in rows}, require_all=True)
        result: list[RecordHolderChange] = []
        for title_id, published_at, payload, previous_payload in rows:
            title, definition = definitions[title_id]
            category = title.category.identity
            now = StandingOutcome.from_payload(payload)
            before = StandingOutcome.from_payload(previous_payload or {})
            result.append(
                RecordHolderChange(
                    record_id=title_id,
                    catalogue_name=definition.name_for_category(category, title.base_title),
                    criterion=RecordCriterion(title.base_title),
                    build_kind=category.kind,
                    edition=category.edition,
                    published_at=published_at.to_stdlib(),
                    holder_build_ids=now.holder_build_ids,
                    previous_holder_build_ids=before.holder_build_ids,
                    metrics=holder_metrics(category.kind, now.holders[0].measurement),
                    previous_metrics=holder_metrics(category.kind, before.holders[0].measurement)
                    if before.holders
                    else {},
                )
            )
        return tuple(result)

    async def _scope(self, filters: RecordListFilters) -> frozenset[int] | None:
        """Resolve a release, edition-specific alias, or all-time scope."""
        key = filters.version if filters.version is not None else filters.version_scope
        if key == RecordVersionShortcut.ALL_TIME:
            return None
        if RELEASE_KEY.fullmatch(key):
            return frozenset({int(key)})
        aliases = select(RecordVersionAlias.version_id).where(
            RecordVersionAlias.name == key, RecordVersionAlias.version_id.is_not(None)
        )
        return frozenset(cast(int, version) for version in await self._active_session().scalars(aliases))

    async def _selection(self, filters: RecordListFilters) -> _RecordSelection:
        return await _RecordSelection.resolve(self._active_session(), await self._scope(filters), filters)

    async def _current(self, filters: RecordListFilters) -> Select[int, Version | None]:
        return (await self._selection(filters)).current(filters)


@dataclass(frozen=True, slots=True)
class _RecordSelection:
    """Resolve release aliases and tags once for a listing and its widened filter choices."""

    scope: frozenset[int] | None
    by_slug: dict[str, int]
    kinds: dict[int, TagSemanticKind]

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
        return cls(scope, by_slug, kinds)

    def current(self, filters: RecordListFilters) -> Select[int, Version | None]:
        """Select current standings for the original filters or a subset of them."""
        statement = current_rows(self.scope)
        current, category = TimelineCurrent, RecordCategory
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
                subtypes = TagRelation.subtype_ids(
                    select(TagDefinition.id).where(TagDefinition.id == tag_id)
                ).subquery()
                tag_conditions.append(
                    select(subtypes.c.tag_id).where(category.has_tag(subtypes.c.tag_id)).correlate(category).exists()
                )
        for group in filters.tag_match.groups(tuple(tag_conditions)):
            statement = statement.where(or_(*group))
        for column, role, slugs, mode in (
            (category.type_ids, TagSemanticKind.PATTERN, filters.pattern_slugs, filters.pattern_match),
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
            statement = statement.where(
                *_category_tag_set(column, ids, mode, tiers=role is TagSemanticKind.RESTRICTION)
            )
            if role is TagSemanticKind.PATTERN and mode is SetMatchMode.EXACT:
                statement = statement.where(func.cardinality(category.type_names) == 0)
        if filters.measurements:
            holder = (
                select(TimelineOutcomeBuild.build_id)
                .join(Build, Build.id == TimelineOutcomeBuild.build_id)
                .where(
                    TimelineOutcomeBuild.outcome_id == current.outcome_id,
                    ~TimelineOutcomeBuild.tied,
                    Build.submission_status == BuildStatus.APPROVED,
                )
                .correlate(current)
            )
            statement = statement.where(filter_measurements(holder, filters.measurements).exists())
        if filters.creator_name_ids:
            statement = statement.where(_holder_has_creators(filters.creator_name_ids, filters.creator_match))
        if filters.door_orientations:
            statement = statement.where(category.orientation.in_(filters.door_orientations))
        if filters.extender_directions:
            statement = statement.where(category.orientation.in_(filters.extender_directions))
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
        holder = holder.where(credit.where(BuildCredit.alias_id.in_(names)).exists())
    else:
        for name in names:
            holder = holder.where(credit.where(BuildCredit.alias_id == name).exists())
        if mode is SetMatchMode.EXACT:
            extra = or_(BuildCredit.alias_id.is_(None), BuildCredit.alias_id.not_in(names))
            holder = holder.where(~credit.where(extra).exists())
    return holder.exists()


def _category_tag_set(
    column: InstrumentedAttribute[list[int]], ids: list[int], match: SetMatchMode, *, tiers: bool
) -> list[ColumnElement[bool]]:
    """Compare tag `ids` with a category tag array, its patterns or its restrictions.

    With `tiers`, ANY and ALL also accept a subtype of a chosen tag, such as a stronger
    restriction tier. EXACT compares the array as stored, so with no IDs it keeps empty arrays.
    """

    def has(chosen: list[int]) -> ColumnElement[bool]:
        if not tiers:
            return column.overlap(chosen)
        subtypes = TagRelation.subtype_ids(select(TagDefinition.id).where(TagDefinition.id.in_(chosen))).subquery()
        return select(subtypes.c.tag_id).where(subtypes.c.tag_id == any_(column)).correlate(RecordCategory).exists()

    if match is SetMatchMode.ANY:
        return [has(ids)]
    if match is SetMatchMode.ALL:
        return [has([tag_id]) for tag_id in ids]
    return [column.contains(ids), column.contained_by(ids)]


def _holder_has_tag(tag_id: int) -> ColumnElement[bool]:
    """Whether a holder's build of the correlated current standing carries `tag_id` or a subtype of it."""
    return (
        select(TimelineOutcomeBuild.build_id)
        .join(Build, Build.id == TimelineOutcomeBuild.build_id)
        .join(TagAssignment, TagAssignment.build_id == Build.id)
        .where(
            TimelineOutcomeBuild.outcome_id == TimelineCurrent.outcome_id,
            ~TimelineOutcomeBuild.tied,
            Build.submission_status == BuildStatus.APPROVED,
            TagAssignment.tag_id.in_(
                TagRelation.subtype_ids(select(TagDefinition.id).where(TagDefinition.id == tag_id))
            ),
        )
        .correlate(TimelineCurrent)
        .exists()
    )


def _changed_at() -> ScalarSelect[Instant]:
    """When Squid last published a change to the correlated current row's title."""
    return (
        select(func.max(TimelinePublication.published_at))
        .where(TimelinePublication.title_id == TimelineCurrent.title_id)
        .correlate(TimelineCurrent)
        .scalar_subquery()
    )


def _as_datetime(value: Instant | None) -> datetime | None:
    return value.to_stdlib() if value is not None else None
