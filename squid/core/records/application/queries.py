"""Public catalogue queries for published and retired records."""

from collections import defaultdict
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Self

from pydantic import TypeAdapter

from squid.core.answer_cache import AnswerCache, AnswerSharing
from squid.core.builds.application.queries import MeasuredBuilds, PublicBuildMention
from squid.core.builds.domain.door_openings import DoorAtOpening
from squid.core.builds.domain.openings import Opening
from squid.core.cache import TtlCache
from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.errors import DataIntegrityError
from squid.core.pagination import FIRST_PAGE, PageSelector
from squid.core.records.application.computation.planning import category_identity
from squid.core.records.application.doors.categories import door_category_lookup
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.span_records import StoredSpanRecord
from squid.core.records.application.metrics import PatternExample
from squid.core.records.application.ports import (
    PublicRecordUnitOfWork,
    RangeCoverage,
    RecordBuildReader,
)
from squid.core.records.application.read_models import (
    ALL_RECORDS,
    ListedResult,
    OpeningRegions,
    PublicRecordDetail,
    PublicRecordSummary,
    PublicSpanRecord,
    RecordCategoryChoices,
    RecordEditionReleases,
    RecordGrouping,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
    RecordPage,
    RecordVariants,
    SpanRecordLink,
)
from squid.core.records.domain import (
    BuildKind,
    RecordCriterion,
    RecordVersionShortcut,
)
from squid.core.records.domain.build_records import BuildRecords
from squid.core.records.domain.categories import CategoryIdentity, CategorySearch
from squid.core.records.domain.regions.openings import DoorRegionResult
from squid.core.tags.domain.models import TagLink
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.domain import Edition
from squid_i18n import current_localization

# Tag and credit edits change listings without a publication, so a cached answer still expires.
_LISTING_TTL_SECONDS = 300.0


class RecordListingCache:
    """One process's record listing pages, and the filter choices it shares with others."""

    def __init__(self, sharing: AnswerSharing) -> None:
        self.pages: TtlCache[Hashable, RecordPage[ListedResult]] = TtlCache(
            ttl_seconds=_LISTING_TTL_SECONDS, max_entries=256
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

    async def build_titles(self, build_id: int) -> BuildRecords:
        """Return the headline titles and size ranges a build holds, and the titles it held.

        Titles at sizes its ranges cover are left out. A build that is not approved has none.
        """
        async with self._uow_factory() as uow:
            won = await uow.record_spans.headlines((build_id,))
            titles = await uow.record_queries.build_titles((build_id,), headlines_only=True, won=won)
        return replace(
            titles.get(build_id, BuildRecords()), spans=won[build_id].for_display() if build_id in won else ()
        )

    async def build_categories(self, build_id: int) -> tuple[CategorySearch, ...]:
        """The category the build competes in with all its restrictions, once per edition it has.

        Builds kept out of records, door families, which compete at many sizes, and categories
        the listings cannot express have none.
        """
        async with self._uow_factory() as uow:
            candidate = await uow.record_candidates.get(build_id)
            if candidate is None or candidate.parameterization is not None:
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

        async def load() -> RecordPage[ListedResult]:
            async with self._uow_factory() as uow:
                page = await uow.record_queries.list_published_records(
                    selector=selector, sort=sort, filters=filters, page_size=page_size, group_by=group_by
                )
                if group_by is not RecordGrouping.SERIES or filters.query or filters.narrows_holders:
                    return page
                return replace(page, spans=await _series_spans(uow, page.items, filters))

        if filters.query or filters.record_ids:
            page = await load()
        else:
            # Loading renders the names, in the viewer's language and title wording.
            wording = (current_localization().locale, display_baseline.get())
            key = (selector, sort, filters, page_size, group_by, wording, await self._publication_marker())
            page = await self._listings.pages.get(key, load)
        holder_ids = tuple(
            dict.fromkeys(build_id for listed in page.items for build_id in listed.result.holder_build_ids)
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
            result = await uow.record_queries.get_title_result(record_id, version)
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

        return await self._listings.choices.get(filters, load, revision=repr(await self._publication_marker()))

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
        detail also has the title's release runs and, for a smallest door, its opening
        regions. A current holder that left the public catalogue is left out while a
        recompute is pending, as after a take-down. Raise `DataIntegrityError` when one is
        missing with no recompute pending, or when the title has no name.
        """
        current = at is None and as_published_at is None
        async with self._uow_factory() as uow:
            result = await uow.record_queries.get_title_result(
                record_id, version, at=at, as_published_at=as_published_at
            )
            if result is None:
                return None
            runs = await uow.record_queries.list_release_runs(record_id) if current else ()
            criteria = await uow.record_queries.list_title_criteria(record_id)
            contenders, tag_links = await _category_search(uow, result.category)
            pending = await uow.record_queries.refresh_pending(result.build_kind)
            ranges = await _RegisteredRanges.load(uow) if result.build_kind is BuildKind.DOOR else _RegisteredRanges()
            regions: DoorRegionResult | None = None
            spans: tuple[StoredSpanRecord, ...] = ()
            identity = result.category
            door = door_category_lookup(identity)
            outcome = result.outcome
            compared = {*outcome.holder_build_ids, *outcome.ties, *(gap.build_id for gap in outcome.gaps)}
            # Regions are compared at one release, so only that scope shows them.
            if (
                current
                and result.criterion is RecordCriterion.SMALLEST
                and (query := DoorRecordQuery.comparing(identity, result.version_id)) is not None
                and door is not None
            ):
                publication = await uow.record_regions.current(query)
                published = publication and publication.published
                if published and published.version_id == result.version_id:
                    regions = published.result
                spans = tuple(
                    record
                    for record in await uow.record_spans.current((query,))
                    if record.span.contains(door.opening)
                    and (record.release and record.release.version_id) == result.version_id
                )
            sized = {*compared, *(regions.build_ids if regions else ())}
            formulas = await uow.record_candidates.door_formulas(sized) if door is not None else {}
        named_ids = tuple(
            dict.fromkeys(
                (
                    *outcome.holder_build_ids,
                    *outcome.ties,
                    *(gap.build_id for gap in outcome.gaps),
                    *(build_id for period in result.history for build_id in period.build_ids),
                    *(build_id for run in runs for build_id in run.holder_build_ids),
                    *(regions.build_ids if regions else ()),
                )
            )
        )
        by_id = {build.id: build for build in await self._builds.get_public_summaries(named_ids)}
        if door is not None:
            for build_id in formulas.keys() & by_id.keys():
                measured = DoorAtOpening.from_formulas(formulas[build_id], door.opening)
                by_id[build_id] = by_id[build_id].at_opening(measured)
        unavailable_ids = [build_id for build_id in outcome.holder_build_ids if build_id not in by_id]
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
        opening_regions = OpeningRegions.from_result(regions, by_id, formulas) if regions else None
        return replace(
            PublicRecordDetail.from_result(result, by_id, runs),
            tag_links=tag_links,
            criteria=criteria,
            contenders=contenders and replace(contenders, version_id=result.version_id),
            changed_at=result.changed_at,
            refresh_pending=pending,
            range_query_id=ranges.covering(result.category, result.version_id),
            opening_regions=opening_regions if opening_regions and opening_regions.builds else None,
            spans=tuple(SpanRecordLink(record.id, record.display_name(), record.span) for record in spans),
        )

    async def span(self, record_id: int) -> PublicSpanRecord | None:
        """Return a record that covers many door openings, with the public builds that win them."""
        async with self._uow_factory() as uow:
            record = await uow.record_spans.get(record_id)
            if record is None:
                return None
            tag_ids = (*sorted(record.query.type_ids), *sorted(record.query.restriction_ids))
            _, tag_links = await uow.record_queries.category_tags(tag_ids)
            formulas = await uow.record_candidates.door_formulas(record.result.build_ids)
        builds = {build.id: build for build in await self._builds.get_public_summaries(record.result.build_ids)}
        return PublicSpanRecord(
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
    slugs, links = await uow.record_queries.category_tags((*identity.shape.type_ids, *identity.restriction_ids))
    return identity.search(slugs, trapdoor_id=await uow.record_queries.trapdoor_id()), links


async def _series_spans(
    uow: PublicRecordUnitOfWork, listed: Sequence[ListedResult], filters: RecordListFilters
) -> dict[int, tuple[SpanRecordLink, ...]]:
    """Find the records over many sizes of each listed series of smallest doors.

    With an opening filter, keep those that include an opening the page lists.
    """
    series: dict[str, tuple[DoorRecordQuery, int, int | None]] = {}
    openings: dict[int, set[Opening]] = defaultdict(set)
    for item in listed:
        result = item.result
        if result.criterion is not RecordCriterion.SMALLEST:
            continue
        query = DoorRecordQuery.comparing(result.category, result.version_id)
        door = door_category_lookup(result.category)
        if query is None or door is None:
            continue
        series[query.key] = query, item.series_id, result.version_id
        openings[item.series_id].add(door.opening)
    links: dict[int, list[SpanRecordLink]] = defaultdict(list)
    for record in await uow.record_spans.current(query for query, _, _ in series.values()):
        _, series_id, version_id = series[record.query.key]
        if (record.release and record.release.version_id) != version_id:
            continue
        if filters.door_opening.expression and not any(map(record.span.contains, openings[series_id])):
            continue
        links[series_id].append(SpanRecordLink(record.id, record.display_name(), record.span))
    return {series_id: tuple(found) for series_id, found in links.items()}


@dataclass(frozen=True, slots=True)
class _RegisteredRanges:
    """Registered door range queries and each edition's up-to-date release."""

    ranges: Sequence[tuple[int, RangeCoverage]] = ()
    current: Mapping[Edition, int | None] = field(default_factory=dict)

    @classmethod
    async def load(cls, uow: PublicRecordUnitOfWork) -> Self:
        ranges = await uow.door_ranges.list_registered()
        editions: set[Edition] = {coverage.edition for _, coverage in ranges}
        return cls(
            ranges, {edition: await uow.record_settings.active_current_version_id(edition) for edition in editions}
        )

    def covering(self, category: CategoryIdentity, version_id: int | None) -> int | None:
        """Return the newest registered range query whose widths include a door record's opening."""
        return max(
            (
                query_id
                for query_id, coverage in self.ranges
                if coverage.covers(category, version_id, current_version_id=self.current[coverage.edition])
            ),
            default=None,
        )
