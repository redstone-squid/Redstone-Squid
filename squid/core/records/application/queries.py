"""Public catalogue queries for published and retired records."""

from collections import OrderedDict
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from time import monotonic
from typing import Self

from squid.core.builds.application.queries import PublicBuildMention
from squid.core.errors import DataIntegrityError
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.records.application.computation.planning import category_identity
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.metrics import PatternExample
from squid.core.records.application.ports import (
    PublicRecordUnitOfWork,
    RangeCoverage,
    RecordBuildReader,
)
from squid.core.records.application.read_models import (
    ALL_RECORDS,
    OpeningRegions,
    PublicRecordDetail,
    PublicRecordSummary,
    RecordCategoryChoices,
    RecordCategorySort,
    RecordCategorySummary,
    RecordEditionReleases,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
    RecordSeries,
)
from squid.core.records.domain import (
    BuildKind,
    RecordCriterion,
    RecordVersionShortcut,
)
from squid.core.records.domain.build_records import BuildRecords
from squid.core.records.domain.categories import CategoryIdentity, CategorySearch
from squid.core.records.domain.regions.openings import DoorWinningRegion
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.domain import Edition

# Tag and credit edits change choices without a publication, so a cached answer still expires.
CHOICES_TTL_SECONDS = 300.0
_CHOICES_LIMIT = 512

type RecordChoiceCache = OrderedDict[tuple[RecordListFilters, Hashable], tuple[float, RecordCategoryChoices]]


class PublicRecordQueryService:
    """Combine records with their holders' public build summaries."""

    def __init__(
        self,
        builds: RecordBuildReader,
        *,
        uow_factory: UnitOfWorkFactory[PublicRecordUnitOfWork],
        choices: RecordChoiceCache | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._builds = builds
        self._choices: RecordChoiceCache = OrderedDict() if choices is None else choices

    async def build_titles(self, build_id: int) -> BuildRecords:
        """Return the titles a build holds, ties or held; a build that is not approved has none."""
        async with self._uow_factory() as uow:
            titles = await uow.record_queries.build_titles((build_id,))
        return titles.get(build_id, BuildRecords())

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
                if search := await _category_search(uow, category_identity(scoped, edition, scoped.restrictions)):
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
    ) -> Page[PublicRecordSummary]:
        """Return one page of current standings in display order, with one summary load for the page."""
        async with self._uow_factory() as uow:
            page = await uow.record_queries.list_published_records(
                selector=selector, sort=sort, filters=filters, page_size=page_size
            )
        holder_ids = tuple(dict.fromkeys(build_id for record in page.items for build_id in record.holder_build_ids))
        builds = {
            build.id: build
            for build in await self._builds.get_public_summaries(holder_ids, include_record_counts=False)
        }
        items = tuple(PublicRecordSummary.from_standing(standing, builds) for standing in page.items)
        return Page(items, page.total, page.next, page.prev)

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
                for build in await self._builds.get_public_summaries(build_ids, include_record_counts=False)
                if build.preview is not None
            }
            for tag, ids in remaining.items():
                if example := next((previews[id] for id in ids if id in previews), None):
                    examples[tag] = example
            offset += 4
        return examples

    async def list_categories(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int = 20,
    ) -> tuple[Page[RecordCategorySummary], tuple[RecordCriterion, ...]]:
        """Return one page of categories in a version scope, and the criteria the listing could show.

        A criterion filter leaves the other criteria out of each category.
        """
        async with self._uow_factory() as uow:
            page = await uow.record_queries.list_record_categories(
                selector=selector, sort=sort, filters=filters, page_size=page_size
            )
            criteria = await uow.record_queries.record_criteria(filters=filters)
            door = any(records[0].standing.build_kind is BuildKind.DOOR for records in page.items)
            ranges = await _RegisteredRanges.load(uow) if door else _RegisteredRanges()
        holder_ids = tuple(
            dict.fromkeys(
                build_id
                for records in page.items
                for record in records
                for build_id in record.standing.holder_build_ids
            )
        )
        mentions = {mention.build_id: mention for mention in await self._builds.get_public_mentions(holder_ids)}
        items = tuple(
            replace(
                RecordCategorySummary.of(records, mentions),
                range_query_id=ranges.covering(records[0].standing.category, records[0].standing.version_id),
            )
            for records in page.items
        )
        return Page(items, page.total, page.next, page.prev), criteria

    async def choices(self, *, filters: RecordListFilters = ALL_RECORDS) -> RecordCategoryChoices:
        """Return what a category or series listing in this scope could be narrowed to.

        Each choice list ignores its own filter, so picking one option keeps the others offered.
        Answers are cached until records are published, an alias moves, or `CHOICES_TTL_SECONDS` pass.
        """
        async with self._uow_factory() as uow:
            key = (filters, await uow.record_queries.publication_marker())
            cached = self._choices.get(key)
            if cached is not None and monotonic() - cached[0] < CHOICES_TTL_SECONDS:
                self._choices.move_to_end(key)
                return cached[1]
            choices = await uow.record_queries.record_category_choices(filters=filters)
        self._choices[key] = (monotonic(), choices)
        self._choices.move_to_end(key)
        while len(self._choices) > _CHOICES_LIMIT:
            self._choices.popitem(last=False)
        return choices

    async def list_series(
        self,
        *,
        criterion: RecordCriterion,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int = 10,
    ) -> tuple[Page[RecordSeries], tuple[RecordCriterion, ...]]:
        """Return one page of series for one criterion, and every criterion the listing could show.

        `criterion` selects the records shown in each series.
        """
        filters = replace(filters, criteria=(criterion,))
        async with self._uow_factory() as uow:
            page = await uow.record_queries.list_record_series(
                selector=selector, sort=sort, filters=filters, page_size=page_size
            )
            criteria = await uow.record_queries.record_criteria(filters=filters)
        holder_ids = tuple(
            dict.fromkeys(
                build_id
                for _, records in page.items
                for record in records
                for build_id in record.standing.holder_build_ids
            )
        )
        mentions = {mention.build_id: mention for mention in await self._builds.get_public_mentions(holder_ids)}
        items = tuple(RecordSeries.of(series_id, records, mentions) for series_id, records in page.items)
        return Page(items, page.total, page.next, page.prev), criteria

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
        builds = {
            build.id: build for build in await self._builds.get_public_summaries(ids, include_record_counts=False)
        }
        return tuple(change.with_builds(builds) for change in changes)

    async def get(
        self,
        record_id: int,
        *,
        version: str = RecordVersionShortcut.ALL_TIME,
        at: datetime | None = None,
        as_published_at: datetime | None = None,
    ) -> PublicRecordDetail | None:
        """Return a record's standing in a scope, with the builds it names.

        `version` is `all_time`, a version ID or an alias name. Read as current, the
        detail also has the title's release runs and, for a smallest door, its opening
        regions. A current holder that left the public catalogue is left out while a
        recompute is pending, as after a take-down. Raise `DataIntegrityError` when one is
        missing with no recompute pending, or when the title has no name.
        """
        current = at is None and as_published_at is None
        async with self._uow_factory() as uow:
            standing = await uow.record_queries.get_title_standing(
                record_id, version, at=at, as_published_at=as_published_at
            )
            if standing is None:
                return None
            runs = await uow.record_queries.list_release_runs(record_id) if current else ()
            criteria = await uow.record_queries.list_title_criteria(record_id)
            contenders = await _category_search(uow, standing.category)
            pending = await uow.record_queries.refresh_pending(standing.build_kind)
            ranges = await _RegisteredRanges.load(uow) if standing.build_kind is BuildKind.DOOR else _RegisteredRanges()
            regions: tuple[DoorWinningRegion, ...] = ()
            identity = standing.category
            # Regions are compared at one release, so only that scope shows them.
            if (
                current
                and standing.criterion is RecordCriterion.SMALLEST
                and (query := DoorRecordQuery.comparing(identity, standing.version_id)) is not None
                and (publication := await uow.record_regions.current(query)) is not None
                and (published := publication.published) is not None
                and published.result is not None
                and published.version_id == standing.version_id
            ):
                regions = published.result.regions
        outcome = standing.outcome
        region_ids = dict.fromkeys(build_id for region in regions for build_id in region.holder_ids)
        named_ids = tuple(
            dict.fromkeys(
                (
                    *outcome.holder_build_ids,
                    *outcome.ties,
                    *(gap.build_id for gap in outcome.gaps),
                    *(build_id for period in standing.history for build_id in period.build_ids),
                    *(build_id for run in runs for build_id in run.holder_build_ids),
                    *region_ids,
                )
            )
        )
        by_id = {build.id: build for build in await self._builds.get_public_summaries(named_ids)}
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
        region_builds = tuple(by_id[build_id] for build_id in region_ids if build_id in by_id)
        return replace(
            PublicRecordDetail.from_standing(standing, by_id, runs),
            criteria=criteria,
            contenders=contenders and replace(contenders, version_id=standing.version_id),
            changed_at=standing.changed_at,
            refresh_pending=pending,
            range_query_id=ranges.covering(standing.category, standing.version_id),
            opening_regions=OpeningRegions(regions, region_builds) if region_builds else None,
        )


async def _category_search(uow: PublicRecordUnitOfWork, identity: CategoryIdentity) -> CategorySearch | None:
    slugs = await uow.record_queries.tag_slugs((*identity.shape.type_ids, *identity.restriction_ids))
    return identity.search(slugs)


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
