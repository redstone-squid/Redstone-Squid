"""Public catalogue queries for published and retired records."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime

from squid.core.actors import ActingContext
from squid.core.builds.application.queries import PublicBuildMention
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
    RecordCategoryChoices,
    RecordCategorySort,
    RecordCategorySummary,
    RecordEditionReleases,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
    RecordSeries,
    TitleStanding,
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

    async def get_standing(
        self,
        title_id: int,
        version_id: int,
        *,
        at: datetime | None = None,
        as_published_at: datetime | None = None,
        context: ActingContext,
    ) -> TitleStanding | None:
        async with self._uow_factory() as uow:
            standing = await uow.records.get_title_standing(
                title_id, str(version_id), at=at, as_published_at=as_published_at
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
    ) -> Page[TitleStanding]:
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
        self, standings: tuple[TitleStanding, ...], *, context: ActingContext
    ) -> tuple[TitleStanding, ...]:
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
                outcome=replace(
                    standing.outcome,
                    frontier=replace(
                        frontier,
                        points=tuple(
                            replace(point, holder_ids=tuple(id_ for id_ in point.holder_ids if id_ in mentions))
                            for point in frontier.points
                        ),
                    ),
                )
                if (frontier := standing.outcome.frontier) is not None
                else standing.outcome,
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
                range_query_id=_covering_range(ranges, records[0].category_key, records[0].version_id),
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

    async def get(
        self,
        record_id: int,
        *,
        version: str = RecordVersionShortcut.ALL_TIME,
        at: datetime | None = None,
        as_published_at: datetime | None = None,
        context: ActingContext,
    ) -> PublicRecordDetail | None:
        """Return a record's standing in a scope, with the builds it names.

        `version` is `all_time`, a version ID or an alias name. Read as current, the
        detail also has the title's release runs and, for a smallest door, its opening
        regions. Raise `DataIntegrityError` when a current holder is unavailable in the
        public catalogue or the title has no name.
        """
        current = at is None and as_published_at is None
        async with self._uow_factory() as uow:
            standing = await uow.records.get_title_standing(record_id, version, at=at, as_published_at=as_published_at)
            if standing is None:
                return None
            runs = await uow.records.list_release_runs(record_id) if current else ()
            criteria = await uow.records.list_title_criteria(record_id)
            pending = await uow.records.refresh_pending(standing.build_kind)
            ranges = await _registered_ranges(uow) if standing.build_kind is BuildKind.DOOR else ()
            regions: tuple[DoorWinningRegion, ...] = ()
            identity = CategoryIdentity.from_key(standing.category_key)
            # Regions are compared at one release, so only that scope shows them.
            if (
                current
                and identity is not None
                and standing.criterion is RecordCriterion.SMALLEST
                and (query := DoorRecordQuery.comparing(identity, standing.version_id)) is not None
                and (publication := await uow.record_regions.current(query)) is not None
                and (published := publication.published) is not None
                and published.result is not None
                and published.version_id == standing.version_id
            ):
                regions = published.result.regions
        if standing.catalogue_name is None:
            msg = "A record title has no name."
            raise DataIntegrityError(msg, context={"record_id": record_id})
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
        by_id = {build.id: build for build in await self._builds.get_public_summaries(named_ids, context=context)}
        unavailable_ids = [build_id for build_id in outcome.holder_build_ids if build_id not in by_id]
        if unavailable_ids and current:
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
            PublicRecordDetail.from_standing(standing, standing.catalogue_name, by_id, runs),
            criteria=criteria,
            changed_at=standing.changed_at,
            refresh_pending=pending,
            range_query_id=_covering_range(ranges, standing.category_key, standing.version_id),
            opening_regions=OpeningRegions(regions, region_builds) if region_builds else None,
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


def _covering_range(
    ranges: Sequence[tuple[int, DoorRangeQuery]], category_key: str, version_id: int | None
) -> int | None:
    """Return the newest registered range query whose widths include a door record's opening."""
    return max(
        (query_id for query_id, query in ranges if query.covers(category_key, version_id)),
        default=None,
    )
