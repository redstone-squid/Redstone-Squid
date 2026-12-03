"""Public catalogue queries for published and retired records."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime

from squid.core.actors import ActingContext
from squid.core.builds.domain import ANY_DOOR_OPENING, DoorOpeningFilter
from squid.core.errors import DataIntegrityError
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.range_analysis import DoorRangeQuery
from squid.core.records.application.metrics import RecordHolderSummary
from squid.core.records.application.models import (
    ALL_RECORDS,
    OpeningRegions,
    PublicRecordDetail,
    PublicRecordSummary,
    PublishedRecordResult,
    RecordCategoryChoices,
    RecordCategorySort,
    RecordCategorySummary,
    RecordEditionReleases,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
    RecordSeries,
    ReleaseStanding,
)
from squid.core.records.application.ports import (
    PublicRecordUnitOfWork,
    RecordBuildReader,
)
from squid.core.records.domain import (
    BuildKind,
    RecordCriterion,
    RecordVersionShortcut,
)
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.regions.openings import DoorWinningRegion
from squid.core.unit_of_work import UnitOfWorkFactory


class PublicRecordQueryService:
    """Combine records with their holders' public build summaries."""

    def __init__(self, builds: RecordBuildReader, *, uow_factory: UnitOfWorkFactory[PublicRecordUnitOfWork]) -> None:
        self._uow_factory = uow_factory
        self._builds = builds

    async def releases(self, *, context: ActingContext) -> tuple[RecordEditionReleases, ...]:
        async with self._uow_factory() as uow:
            return await uow.records.list_releases()

    async def release_standing(
        self, record_id: int, version_id: int, *, context: ActingContext
    ) -> dict[str, object] | None:
        async with self._uow_factory() as uow:
            record = await uow.records.stored_record(record_id)
            if record is None:
                return None
            return await uow.records.release_outcome_at(
                kind=record.kind, category_key=record.category_key, criterion=record.criterion, version_id=version_id
            )

    async def get_release_standing(
        self,
        title_id: int,
        version_id: int,
        *,
        at: datetime | None = None,
        as_published_at: datetime | None = None,
        context: ActingContext,
    ) -> ReleaseStanding | None:
        async with self._uow_factory() as uow:
            standing = await uow.records.get_release_standing(
                title_id=title_id, version_id=version_id, at=at, as_published_at=as_published_at
            )
        if standing is None:
            return None
        (standing,) = await self._mention_standing_holders((standing,), context=context)
        return standing

    async def list_release_standings(
        self,
        version_id: int,
        *,
        kind: BuildKind | None = None,
        criterion: RecordCriterion | None = None,
        selector: PageSelector = FIRST_PAGE,
        page_size: int = 20,
        opening: DoorOpeningFilter = ANY_DOOR_OPENING,
        context: ActingContext,
    ) -> Page[ReleaseStanding]:
        async with self._uow_factory() as uow:
            page = await uow.records.list_release_standings(
                version_id=version_id,
                kind=kind,
                criterion=criterion,
                selector=selector,
                page_size=page_size,
                opening=opening,
            )
        return replace(page, items=await self._mention_standing_holders(page.items, context=context))

    async def _mention_standing_holders(
        self, standings: tuple[ReleaseStanding, ...], *, context: ActingContext
    ) -> tuple[ReleaseStanding, ...]:
        ids = dict.fromkeys(id_ for standing in standings for id_ in standing.holder_build_ids)
        ids.update(
            dict.fromkeys(id_ for standing in standings for period in standing.history for id_ in period.build_ids)
        )
        if not ids:
            return standings
        mentions = {
            build.build_id: build for build in await self._builds.get_public_mentions(tuple(ids), context=context)
        }
        return tuple(
            replace(
                standing,
                holders=tuple(mentions[id_] for id_ in standing.holder_build_ids if id_ in mentions),
                frontier=replace(
                    standing.frontier,
                    points=tuple(
                        replace(point, holder_ids=tuple(id_ for id_ in point.holder_ids if id_ in mentions))
                        for point in standing.frontier.points
                    ),
                )
                if standing.frontier is not None
                else None,
                history=tuple(
                    replace(
                        period,
                        holders=tuple(
                            RecordHolderSummary(
                                holder.build_id,
                                holder.catalogue_name,
                                holder.creators,
                                holder.preview,
                                holder.author_name,
                                ai_generated=holder.ai_generated,
                            )
                            for id_ in period.build_ids
                            if (holder := mentions.get(id_)) is not None
                        ),
                    )
                    for period in standing.history
                ),
            )
            for standing in standings
        )

    async def list_page(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordListSort = RecordListSort.ID,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int = 20,
        context: ActingContext,
    ) -> Page[PublicRecordSummary]:
        """Return one page of current results in display order, with one summary load for the page."""
        async with self._uow_factory() as uow:
            page = await uow.records.list_published_records(
                selector=selector, sort=sort, filters=filters, page_size=page_size
            )
        holder_ids = tuple(dict.fromkeys(build_id for record in page.items for build_id in record.holder_build_ids))
        builds = {build.id: build for build in await self._builds.get_public_summaries(holder_ids, context=context)}
        items = tuple(PublicRecordSummary.with_builds(record, builds) for record in page.items)
        return Page(items, page.total, page.next, page.prev)

    async def list_categories(
        self,
        *,
        version_scope: RecordVersionShortcut,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int = 20,
        context: ActingContext,
    ) -> tuple[Page[RecordCategorySummary], RecordCategoryChoices]:
        """Return one page of categories in a version scope, and what the listing could be narrowed to.

        `filters.version_scopes` is replaced by `version_scope`. Other filters apply to the
        records shown, so a criterion filter leaves the other criteria out of each category.
        """
        filters = replace(filters, version_scopes=(version_scope,))
        async with self._uow_factory() as uow:
            page = await uow.records.list_record_categories(
                selector=selector, sort=sort, filters=filters, page_size=page_size
            )
            choices = await uow.records.record_category_choices(filters=filters)
            door = any(records[0].build_kind is BuildKind.DOOR for records in page.items)
            ranges = await _registered_ranges(uow) if door else ()
        holder_ids = tuple(
            dict.fromkeys(
                build_id for records in page.items for record in records for build_id in record.holder_build_ids
            )
        )
        mentions = {
            mention.build_id: mention for mention in await self._builds.get_public_mentions(holder_ids, context=context)
        }
        items = tuple(
            replace(
                RecordCategorySummary.of(records, mentions),
                range_query_id=_covering_range(ranges, records[0]),
            )
            for records in page.items
        )
        return Page(items, page.total, page.next, page.prev), choices

    async def list_series(
        self,
        *,
        version_scope: RecordVersionShortcut,
        criterion: RecordCriterion,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int = 10,
        context: ActingContext,
    ) -> tuple[Page[RecordSeries], RecordCategoryChoices]:
        """Return one page of series for one criterion, and what the listing could be narrowed to.

        `version_scope` and `criterion` replace those filters. Choices count categories, as
        `list_categories` does.
        """
        filters = replace(filters, version_scopes=(version_scope,), criteria=(criterion,))
        async with self._uow_factory() as uow:
            page = await uow.records.list_record_series(
                selector=selector, sort=sort, filters=filters, page_size=page_size
            )
            choices = await uow.records.record_category_choices(filters=filters, use_cache=True)
            await uow.commit()
        holder_ids = tuple(
            dict.fromkeys(
                build_id for _, records in page.items for record in records for build_id in record.holder_build_ids
            )
        )
        mentions = {
            mention.build_id: mention for mention in await self._builds.get_public_mentions(holder_ids, context=context)
        }
        items = tuple(RecordSeries.of(key, records, mentions) for key, records in page.items)
        return Page(items, page.total, page.next, page.prev), choices

    async def holder_changes(
        self,
        *,
        version_scope: RecordVersionShortcut,
        filters: RecordListFilters = ALL_RECORDS,
        limit: int = 5,
        context: ActingContext,
    ) -> tuple[RecordHolderChange, ...]:
        """Return the latest new, tied, or broken records in a version scope, newest first."""
        async with self._uow_factory() as uow:
            changes = await uow.records.list_holder_changes(
                filters=replace(filters, version_scopes=(version_scope,)), limit=limit
            )
        ids = tuple(
            dict.fromkeys(
                id for change in changes for id in (*change.holder_build_ids, *change.previous_holder_build_ids)
            )
        )
        builds = {build.id: build for build in await self._builds.get_public_summaries(ids, context=context)}
        return tuple(change.with_builds(builds) for change in changes)

    async def get(self, record_id: int, *, context: ActingContext) -> PublicRecordDetail | None:
        """Return a record's current result, or its retired state, with the builds it names.

        Raise `DataIntegrityError` when a current result has no holders or any
        holder is unavailable in the public catalogue.
        """
        async with self._uow_factory() as uow:
            result = await uow.records.get_latest_record(record_id)
            if result is None:
                return None
            history = await uow.records.get_record_history(record_id)
            siblings = await uow.records.list_siblings(record_id)
            release_coverage = await uow.records.get_release_coverage(record_id)
            ranges = await _registered_ranges(uow) if result.build_kind is BuildKind.DOOR else ()
            regions: tuple[DoorWinningRegion, ...] = ()
            identity = CategoryIdentity.from_key(result.category_key)
            query = (
                DoorRecordQuery.comparing(identity, result.version_id)
                if identity is not None and result.criterion is RecordCriterion.SMALLEST
                else None
            )
            # A versioned record matches only the release its category was last compared at.
            if (
                query is not None
                and (publication := await uow.record_regions.current(query)) is not None
                and (published := publication.published) is not None
                and published.result is not None
                and published.version_id == result.version_id
            ):
                regions = published.result.regions
        if result.result_id is not None and not result.holder_build_ids:
            msg = "A current record result has no holders."
            raise DataIntegrityError(msg, context={"record_id": record_id, "result_id": result.result_id})
        gap_ids = dict.fromkeys(gap.build_id for gap in result.gaps)
        history_ids = dict.fromkeys(build_id for period in history for build_id in period.build_ids)
        region_ids = dict.fromkeys(build_id for region in regions for build_id in region.holder_ids)
        named_ids = tuple(
            dict.fromkeys((*result.holder_build_ids, *result.tied_build_ids, *gap_ids, *history_ids, *region_ids))
        )
        found = await self._builds.get_public_summaries(named_ids, context=context)
        by_id = {build.id: build for build in found}
        unavailable_ids = [build_id for build_id in result.holder_build_ids if build_id not in by_id]
        if unavailable_ids:
            msg = "A published record references holder builds that are unavailable to the public catalogue."
            raise DataIntegrityError(
                msg,
                context={"record_id": record_id, "unavailable_holder_build_ids": unavailable_ids},
            )
        detail = PublicRecordDetail.with_builds(result, by_id, history, siblings)
        region_builds = tuple(by_id[build_id] for build_id in region_ids if build_id in by_id)
        return replace(
            detail,
            range_query_id=_covering_range(ranges, result),
            opening_regions=OpeningRegions(regions, region_builds) if region_builds else None,
            release_coverage=release_coverage,
        )


async def _registered_ranges(uow: PublicRecordUnitOfWork) -> tuple[tuple[int, DoorRangeQuery], ...]:
    """Resolve moving range queries before matching them to a catalogue release."""
    queries = await uow.record_ranges.list_registered()
    pins = {
        edition: await uow.records.active_current_version_id(edition)
        for edition in {query.edition for _, query in queries if query.follow_current_version}
    }
    return tuple(
        (query_id, query.model_copy(update={"version_id": pins[query.edition], "follow_current_version": False}))
        if query.follow_current_version
        else (query_id, query)
        for query_id, query in queries
        if not query.follow_current_version or pins[query.edition] is not None
    )


def _covering_range(ranges: Sequence[tuple[int, DoorRangeQuery]], record: PublishedRecordResult) -> int | None:
    """Return the newest registered range query whose widths include a door record's opening."""
    return max(
        (query_id for query_id, query in ranges if query.covers(record.category_key, record.version_id)),
        default=None,
    )
