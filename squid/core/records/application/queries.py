"""Public catalogue queries for published and retired records."""

from collections import defaultdict
from collections.abc import Hashable, Sequence
from dataclasses import replace
from datetime import datetime

from pydantic import TypeAdapter

from squid.core.answer_cache import AnswerCache, AnswerSharing
from squid.core.builds.application.queries import MeasuredBuilds, PublicBuildMention
from squid.core.builds.domain import DoorOpeningFilter, DoorOrientation
from squid.core.builds.domain.door_openings import DoorAtOpening
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.openings import Opening
from squid.core.cache import TtlCache
from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.errors import DataIntegrityError
from squid.core.filters import SetMatchMode
from squid.core.pagination import FIRST_PAGE, PageSelector
from squid.core.records.application.computation.brackets import category_identity
from squid.core.records.application.doors.categories import door_category_lookup
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.multi_size_records import StoredMultiSizeRecord
from squid.core.records.application.metrics import PatternExample
from squid.core.records.application.ports import (
    PublicRecordUnitOfWork,
    RecordBuildReader,
)
from squid.core.records.application.read_models import (
    ALL_RECORDS,
    ListedRecord,
    OpeningRegions,
    PublicMultiSizeRecord,
    PublicRecordDetail,
    PublicRecordSummary,
    RecordCategoryChoices,
    RecordEditionReleases,
    RecordGrouping,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
    RecordOverview,
    RecordOverviewRow,
    RecordPage,
    RecordVariants,
)
from squid.core.records.domain import (
    RecordCriterion,
    RecordVersionShortcut,
)
from squid.core.records.domain.categories import CategoryIdentity, CategorySearch
from squid.core.records.domain.holdings import BuildHoldings, MultiSizeRecordRef
from squid.core.tags.domain.models import TagLink
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.domain import Edition
from squid_i18n import current_localization

# Tag and credit edits change listings without a publication, so a cached answer still expires.
_LISTING_TTL_SECONDS = 300.0


_DEFAULT_RESTRICTIONS = ("not-locational", "not-directional")
_OVERVIEW: tuple[tuple[DoorOrientation, tuple[str, ...]], ...] = (
    ("Door", ()),
    ("Trapdoor", ()),
    ("Door", ("full-seamless",)),
    ("Trapdoor", ("full-seamless",)),
    ("Door", ("full-seamless", "no-slime-blocks")),
    ("Door", ("full-seamless", "no-observers")),
    ("Door", ("full-seamless", "no-slime-blocks", "no-observers")),
    ("Door", ("full-floor-hipster",)),
)


class RecordListingCache:
    """One process's record listing pages, and the filter choices it shares with others."""

    def __init__(self, sharing: AnswerSharing) -> None:
        self.pages: TtlCache[Hashable, RecordPage[ListedRecord]] = TtlCache(
            ttl_seconds=_LISTING_TTL_SECONDS, max_entries=256
        )
        self.overviews: TtlCache[Hashable, tuple[tuple[ListedRecord, ...], ...]] = TtlCache(
            ttl_seconds=_LISTING_TTL_SECONDS, max_entries=32
        )
        self.choices = AnswerCache(
            "record-choices", TypeAdapter(RecordCategoryChoices), sharing, ttl_seconds=_LISTING_TTL_SECONDS
        )


class PublicRecordQueryService:
    """Combine records with their holders' public build summaries."""

    def __init__(
        self,
        builds: RecordBuildReader,
        *,
        uow_factory: UnitOfWorkFactory[PublicRecordUnitOfWork],
        listings: RecordListingCache | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._builds = builds
        self._listings = listings or RecordListingCache(AnswerSharing())

    async def build_holdings(self, build_id: int) -> BuildHoldings:
        """Return the headline records and size ranges a build holds, and the records it held.

        Titles at sizes its ranges cover are left out. A build that is not approved has none.
        """
        async with self._uow_factory() as uow:
            won = await uow.multi_size_records.headlines((build_id,))
            titles = await uow.record_queries.build_holdings((build_id,), headlines_only=True, won=won)
        return replace(
            titles.get(build_id, BuildHoldings()), multi_size=won[build_id].for_display() if build_id in won else ()
        )

    async def build_categories(self, build_id: int) -> tuple[CategorySearch, ...]:
        """The category the build competes in with all its restrictions, once per edition it has.

        Builds kept out of records have none, nor do door families, which compete at many sizes,
        flying machines, which compete in a category for each direction, and other categories the
        listings cannot express.
        """
        async with self._uow_factory() as uow:
            candidate = await uow.record_candidates.get(build_id)
            if candidate is None or candidate.formulas is not None or candidate.kind is BuildKind.FLYING_MACHINE:
                return ()
            searches = []
            for edition in sorted(candidate.editions):
                scoped = candidate.for_edition(edition)
                search, _ = await _category_search(uow, category_identity(scoped, edition, scoped.restrictions))
                if search:
                    searches.append(search)
        return tuple(searches)

    async def releases(self) -> tuple[RecordEditionReleases, ...]:
        async with self._uow_factory() as uow:
            return await uow.record_queries.list_releases()

    async def catalogue_offset(self, record_id: int, *, filters: RecordListFilters) -> int | None:
        """Find the record's zero-based position in a filtered catalogue."""
        async with self._uow_factory() as uow:
            return await uow.record_queries.catalogue_offset(record_id, filters=filters)

    async def overview(self, edition: Edition, version: str, criteria: tuple[RecordCriterion, ...]) -> RecordOverview:
        """Show popular square doors, including combinations buried in catalogue order."""
        key = (
            edition,
            version,
            criteria,
            current_localization().locale,
            display_baseline.get(),
            await self._publication_marker(),
        )

        async def load() -> tuple[tuple[ListedRecord, ...], ...]:
            common = RecordListFilters(
                edition=edition,
                version=version,
                criteria=criteria,
                build_kinds=(BuildKind.DOOR,),
                door_opening=DoorOpeningFilter.parse("nxnx1, n>=2"),
                pattern_slugs=("regular",),
                pattern_match=SetMatchMode.EXACT,
                restriction_match=SetMatchMode.EXACT,
            )
            filters = [
                replace(
                    common,
                    door_orientations=(orientation,),
                    restriction_slugs=(*_DEFAULT_RESTRICTIONS, *extra),
                )
                for orientation, extra in _OVERVIEW
            ]
            async with self._uow_factory() as uow:
                return await uow.record_queries.overview_rows(filters)

        rows = await self._listings.overviews.get(key, load)
        ids = tuple(dict.fromkeys(id_ for row in rows for item in row for id_ in item.record.holder_build_ids))
        builds = {build.id: build for build in await self._builds.get_public_summaries(ids, include_holding=False)}
        return RecordOverview(
            tuple(
                RecordOverviewRow(
                    orientation,
                    (*_DEFAULT_RESTRICTIONS, *extra),
                    tuple(PublicRecordSummary.from_listed(item, builds) for item in row),
                )
                for (orientation, extra), row in zip(_OVERVIEW, rows, strict=True)
                if row
            ),
            await self.releases(),
        )

    async def list_page(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordListSort = RecordListSort.ID,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int = 20,
        group_by: RecordGrouping | None = None,
    ) -> RecordPage[PublicRecordSummary]:
        """Return one page of current results in display order, with one summary load for the page.

        With `group_by`, each group's records stay together and on one page; see `RecordGrouping`.
        Results are cached until records are published, an alias moves, or five minutes pass, except for
        searches and lookups by record ID.
        Holder summaries are always current.
        """

        async def load() -> RecordPage[ListedRecord]:
            async with self._uow_factory() as uow:
                page = await uow.record_queries.list_published_records(
                    selector=selector, sort=sort, filters=filters, page_size=page_size, group_by=group_by
                )
                if group_by is not RecordGrouping.SERIES or filters.query or filters.narrows_holders:
                    return page
                return replace(page, multi_size_records=await _multi_size_records(uow, page.items, filters))

        if filters.query or filters.record_ids:
            page = await load()
        else:
            # Loading renders the names, in the viewer's language and title wording.
            wording = (current_localization().locale, display_baseline.get())
            key = (selector, sort, filters, page_size, group_by, wording, await self._publication_marker())
            page = await self._listings.pages.get(key, load)
        holder_ids = tuple(
            dict.fromkeys(build_id for listed in page.items for build_id in listed.record.holder_build_ids)
        )
        builds = {
            build.id: build for build in await self._builds.get_public_summaries(holder_ids, include_holding=False)
        }
        return page.with_items(PublicRecordSummary.from_listed(listed, builds) for listed in page.items)

    async def summary(self, record_id: int, *, version: str) -> PublicRecordSummary | None:
        """Return a record's current result in one scope as listings show it. Retired records have none."""
        page = await self.list_page(filters=RecordListFilters(record_ids=(record_id,), version=version), page_size=1)
        return next(iter(page.items), None)

    async def variants(self, record_id: int, *, version: str) -> RecordVariants | None:
        """Return the records one change away from a record in one scope, or None for an unknown record."""
        async with self._uow_factory() as uow:
            return await uow.record_queries.list_variants(record_id, version)

    async def competitors(self, record_id: int, *, version: str) -> MeasuredBuilds | None:
        """Return the builds a record compares in one scope, holders included, or None for an unknown record."""
        async with self._uow_factory() as uow:
            result = await uow.record_queries.get_in_scope(record_id, version)
            if result is None:
                return None
            search, _ = await _category_search(uow, result.category)
        if search is None:
            return MeasuredBuilds((), 0)
        return await self._builds.measured(replace(search, version_id=result.version_id).filters)

    async def pattern_examples(self, tag_ids: Sequence[int]) -> dict[int, PatternExample]:
        """Choose the newest visible holder with a preview for each pattern."""
        if not tag_ids:
            return {}
        async with self._uow_factory() as uow:
            candidates = await uow.record_queries.pattern_holders(tag_ids)

        examples: dict[int, PatternExample] = {}
        # Check the first few holders of every pattern together. Only read deeper
        # into the list for patterns whose holders did not have a public preview.
        offset = 0
        while remaining := {
            tag: ids[offset : offset + 4]
            for tag, ids in candidates.items()
            if tag not in examples and len(ids) > offset
        }:
            build_ids = tuple(dict.fromkeys(id for ids in remaining.values() for id in ids))
            previews = {
                build.id: PatternExample(build.id, build.given_name or build.catalogue_name.inline, build.preview)
                for build in await self._builds.get_public_summaries(build_ids, include_holding=False)
                if build.preview is not None
            }
            for tag, ids in remaining.items():
                if example := next((previews[id] for id in ids if id in previews), None):
                    examples[tag] = example
            offset += 4
        return examples

    async def choices(self, *, filters: RecordListFilters = ALL_RECORDS) -> RecordCategoryChoices:
        """Return what a record listing in this scope could be narrowed to.

        Each choice list ignores its own filter, so picking one option keeps the others offered.
        Once records are published, an alias moves, or five minutes pass, the first reader still gets
        the cached answer while a new one loads.
        """

        async def load() -> RecordCategoryChoices:
            async with self._uow_factory() as uow:
                return await uow.record_queries.record_category_choices(filters=filters)

        revision = repr(await self._publication_marker())
        return (await self._listings.choices.get(filters, load, revision=revision)).localized()

    async def _publication_marker(self) -> Hashable:
        async with self._uow_factory() as uow:
            return await uow.record_queries.publication_marker()

    async def holder_changes(
        self, *, filters: RecordListFilters = ALL_RECORDS, limit: int = 5
    ) -> tuple[RecordHolderChange, ...]:
        """Return the latest new, tied, or broken records in a version scope, newest first."""
        async with self._uow_factory() as uow:
            changes = await uow.record_queries.list_holder_changes(filters=filters, limit=limit)
        ids = tuple(
            dict.fromkeys(
                id for change in changes for id in (*change.holder_build_ids, *change.previous_holder_build_ids)
            )
        )
        builds = {build.id: build for build in await self._builds.get_public_summaries(ids, include_holding=False)}
        return tuple(change.with_builds(builds) for change in changes)

    async def get(
        self,
        record_id: int,
        *,
        version: str = RecordVersionShortcut.ALL_TIME,
        at: datetime | None = None,
        as_published_at: datetime | None = None,
    ) -> PublicRecordDetail | None:
        """Return a record's result in a scope, with the builds it names.

        Expandable doors it compares are measured at its opening. `version` is `all_time`, a
        version ID or an alias name. Read as current, the
        detail also has the record's release runs and, for a smallest door, the records over
        many sizes that include it. A current holder that left the public catalogue is left out while a
        recompute is pending, as after a take-down. Raise `DataIntegrityError` when one is
        missing with no recompute pending, or when the record has no name.
        """
        current = at is None and as_published_at is None
        async with self._uow_factory() as uow:
            result = await uow.record_queries.get_in_scope(record_id, version, at=at, as_published_at=as_published_at)
            if result is None:
                return None
            runs = await uow.record_queries.list_release_runs(record_id) if current else ()
            criteria = await uow.record_queries.list_criteria(record_id)
            contenders, tag_links = await _category_search(uow, result.category)
            pending = await uow.record_queries.refresh_pending(result.build_kind)
            wider: tuple[StoredMultiSizeRecord, ...] = ()
            identity = result.category
            door = door_category_lookup(identity)
            ranking = result.result.ranking
            compared = {
                *ranking.holder_ids,
                *ranking.tied_ids,
                *(gap.build_id for gap in ranking.gaps),
            }
            if (
                current
                and result.criterion is RecordCriterion.SMALLEST
                and (query := DoorRecordQuery.comparing(identity, result.version_id)) is not None
                and door is not None
            ):
                wider = tuple(
                    record
                    for record in await uow.multi_size_records.current((query,))
                    if record.span.contains(door.opening)
                    and (record.release and record.release.version_id) == result.version_id
                )
            formulas = await uow.record_candidates.door_formulas(compared) if door is not None else {}
        named_ids = tuple(
            dict.fromkeys(
                (
                    *ranking.holder_ids,
                    *ranking.tied_ids,
                    *(gap.build_id for gap in ranking.gaps),
                    *(build_id for period in result.history for build_id in period.build_ids),
                    *(build_id for run in runs for build_id in run.holder_build_ids),
                )
            )
        )
        by_id = {build.id: build for build in await self._builds.get_public_summaries(named_ids)}
        if door is not None:
            for build_id in formulas.keys() & by_id.keys():
                measured = DoorAtOpening.from_formulas(formulas[build_id], door.opening)
                by_id[build_id] = by_id[build_id].at_opening(measured)
        unavailable_ids = [build_id for build_id in ranking.holder_ids if build_id not in by_id]
        if unavailable_ids and current and not pending:
            msg = "A published record references holder builds that are unavailable to the public catalogue."
            raise DataIntegrityError(
                msg,
                context={"record_id": record_id, "unavailable_holder_build_ids": unavailable_ids},
            )
        runs = tuple(
            replace(
                run,
                holders=tuple(
                    PublicBuildMention.from_summary(by_id[id_]) for id_ in run.holder_build_ids if id_ in by_id
                ),
            )
            for run in runs
        )
        return replace(
            PublicRecordDetail.from_result(result, by_id, runs),
            tag_links=tag_links,
            criteria=criteria,
            contenders=contenders and replace(contenders, version_id=result.version_id),
            changed_at=result.changed_at,
            refresh_pending=pending,
            multi_size_records=tuple(record.ref() for record in wider),
        )

    async def span(self, record_id: int) -> PublicMultiSizeRecord | None:
        """Return a record that covers many door openings, with the public builds that win them."""
        async with self._uow_factory() as uow:
            record = await uow.multi_size_records.get(record_id)
            if record is None:
                return None
            tag_ids = (*sorted(record.query.pattern_ids), *sorted(record.query.restriction_ids))
            _, tag_links = await uow.record_queries.category_tags(tag_ids)
            formulas = await uow.record_candidates.door_formulas(record.result.build_ids)
        builds = {build.id: build for build in await self._builds.get_public_summaries(record.result.build_ids)}
        return PublicMultiSizeRecord(
            record_id=record.id,
            catalogue_name=record.display_name(),
            edition=record.query.edition,
            release=record.release,
            span=record.span,
            openings=OpeningRegions.from_result(record.result, builds, formulas),
            tag_links=tag_links,
            changed_at=record.changed_at,
            retired=record.retired,
        )


async def _category_search(
    uow: PublicRecordUnitOfWork, identity: CategoryIdentity
) -> tuple[CategorySearch | None, tuple[TagLink, ...]]:
    slugs, links = await uow.record_queries.category_tags((*identity.shape.pattern_ids, *identity.restriction_ids))
    return identity.search(slugs, trapdoor_id=await uow.record_queries.trapdoor_id()), links


async def _multi_size_records(
    uow: PublicRecordUnitOfWork, listed: Sequence[ListedRecord], filters: RecordListFilters
) -> dict[int, tuple[MultiSizeRecordRef, ...]]:
    """Find the records over many sizes of each listed series of smallest doors.

    With an opening filter, keep those that include an opening the page lists.
    """
    series: dict[str, tuple[DoorRecordQuery, int, int | None]] = {}
    openings: dict[int, set[Opening]] = defaultdict(set)
    for item in listed:
        result = item.record
        if result.criterion is not RecordCriterion.SMALLEST:
            continue
        query = DoorRecordQuery.comparing(result.category, result.version_id)
        door = door_category_lookup(result.category)
        if query is None or door is None:
            continue
        series[query.key] = query, item.series_id, result.version_id
        openings[item.series_id].add(door.opening)
    links: dict[int, list[MultiSizeRecordRef]] = defaultdict(list)
    for record in await uow.multi_size_records.current(query for query, _, _ in series.values()):
        _, series_id, version_id = series[record.query.key]
        if (record.release and record.release.version_id) != version_id:
            continue
        if filters.door_opening.expression and not any(map(record.span.contains, openings[series_id])):
            continue
        links[series_id].append(record.ref())
    return {series_id: tuple(found) for series_id, found in links.items()}
