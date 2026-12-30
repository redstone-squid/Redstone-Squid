"""Families compete through ordinary publication and retain the evaluated source facts."""

from datetime import UTC, datetime
from functools import partial

import anyio
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import AnonymousActor, UserActor, WorkerActor
from squid.core.builds.domain import BuildListFilters, BuildStatus, DoorOpeningFilter
from squid.core.builds.domain.door_form import ExpandableDoor
from squid.core.builds.domain.expansion import ExpansionBuildDimensions
from squid.core.builds.domain.measurements import BuildSize, DoorMeasurements
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import BuildCredit, Door
from squid.core.catalogue.application import CatalogueStatsService
from squid.core.permissions.application.services import PermissionService
from squid.core.records.application import RecordComputationService, RecordService
from squid.core.records.application.queries import PublicRecordQueryService
from squid.core.records.application.read_models import RecordGrouping, RecordListFilters, VolumeRange
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.models import MultiSizeRecordHolder
from squid.core.search.application import SearchService
from squid.core.search.application.results import MultiSizeSearchHit
from squid.core.search.domain import SearchRequest, SearchScope
from squid.core.search.infrastructure.projection import SearchProjectionLoader, SearchProjectionRepository
from squid.core.search.models import SearchProjectionQueueItem
from tests.integration.records.test_live import document
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER
from tests.support.public_builds import public_builds


async def test_ordinary_publication_uses_saved_configuration_and_survives_source_edits(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        await session.flush()
        expansion = document()
        geometry = ExpansionBuildDimensions(width="ceil(n/2)", height=5, depth=2)
        variant = expansion.branches[0].model_copy(update={"volume": None, "build_dimensions": geometry})
        family = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            scaling=ExpandableDoor(
                expansion.model_copy(update={"branches": (variant,)}),
                DoorMeasurements(
                    door_dimensions=(99, 3, None), size=BuildSize(dimensions=(1, 1, 1)), normal_opening_time=0
                ),
            ),
            completion_at=Instant(datetime(2000, 1, 1, tzinfo=UTC)),
        )
        fixed = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=6,
            door_height=3,
            width=10,
            height=10,
            depth=1,
            normal_opening_time=10,
            completion_at=Instant(datetime(2020, 1, 1, tzinfo=UTC)),
        )
        family.build_credits = [BuildCredit(position=0, name="Alice")]
        fixed.build_credits = [BuildCredit(position=0, name="Bob")]
        session.add_all([family, fixed])
        await session.flush()
        family_id, fixed_id = family.id, fixed.id
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    computation = partial(RecordComputationService, uow_factory=factory, compute_limiter=anyio.CapacityLimiter(1))
    await computation(actor=AnonymousActor()).rebuild(kinds=(BuildKind.DOOR,))
    async with factory() as uow:
        listing = [listed.record for listed in (await uow.record_queries.list_published_records(page_size=20)).items]
        assert len(listing) == len(RecordCriterion)
        assert all("6x3" in r.name.formal.first_line for r in listing)
        smallest = next(r for r in listing if r.criterion is RecordCriterion.SMALLEST)
        first = next(r for r in listing if r.criterion is RecordCriterion.FIRST)
        assert smallest.holder_build_ids == (family_id,)
        assert first.holder_build_ids == (fixed_id,)
        result = await uow.record_queries.get_in_scope(smallest.record_id, "all_time")
        assert result is not None
        measurements = result.result.measurements[family_id]
        configuration_ids = measurements["configuration_ids"]
        assert isinstance(configuration_ids, list)
        assert len(configuration_ids) == 1
        assert dict(measurements) == {
            "opening": [6, 3, 1],
            "configuration_ids": configuration_ids,
            "volume": 30,
            "timing": [3, None, None, None, None, None],
        }
        # The family has no completion date, so its holder periods are incomplete.
        assert not result.result.history_complete
    records = PublicRecordQueryService(public_builds(factory), uow_factory=factory)
    detail = await records.get(smallest.record_id)
    assert detail is not None
    (link,) = detail.multi_size_records
    assert link.catalogue_name.inline == "Smallest 3 high Door"
    page = await records.list_page(group_by=RecordGrouping.SERIES)
    assert page.multi_size_records == {page.items[0].series_id: (link,)}
    for opening, listed in (("6x3", True), ("3x6", False)):
        filters = RecordListFilters(door_opening=DoorOpeningFilter.parse(opening))
        page = await records.list_page(group_by=RecordGrouping.SERIES, filters=filters)
        assert bool(page.multi_size_records) is listed
    span = await records.span(link.record_id)
    assert span is not None
    assert [build.id for build in span.openings.builds] == [family_id]
    (held,) = span.openings.regions
    assert held.region.domain.origin == (1, 3, 1)
    assert held.volume == VolumeRange(minimum=10, maximum=None)

    # The door's page names the range, not the record at a size inside it.
    titles = await records.build_holdings(family_id)
    (won,) = titles.multi_size
    assert (won.record_id, [region.domain.origin for region in won.regions]) == (link.record_id, [(1, 3, 1)])
    assert smallest.record_id not in {title.record_id for title in titles.held}
    stats = await CatalogueStatsService(uow_factory=factory).creator_stats(BuildListFilters())
    assert [(span.record_id, span.build_id) for span in stats.multi_size_records] == [(link.record_id, family_id)]
    assert stats.record_builds == 2
    fixed_titles = await records.build_holdings(fixed_id)
    assert not fixed_titles.multi_size
    assert first.record_id in {title.record_id for title in fixed_titles.held}

    # Ranges stored by a release without headlines or search get both from the next rebuild, unchanged or not.
    async with sessions.begin() as session:
        await session.execute(update(MultiSizeRecordHolder).values(headline=False))
        await session.execute(
            delete(SearchProjectionQueueItem).where(SearchProjectionQueueItem.resource_kind == "span")
        )
    assert not (await records.build_holdings(family_id)).multi_size
    await computation(actor=AnonymousActor()).rebuild(kinds=(BuildKind.DOOR,))
    assert (await records.build_holdings(family_id)).multi_size == titles.multi_size

    async def search(text: str) -> list[MultiSizeSearchHit]:
        async with factory() as uow:
            while (await uow.search_projection.process_batch())[0]:
                pass
            await uow.commit()
        page = await SearchService(uow_factory=factory, builds=public_builds(factory)).search(
            SearchRequest(text, scope=SearchScope.ALL)
        )
        return [hit for hit in page.hits if isinstance(hit, MultiSizeSearchHit)]

    (hit,) = await search("smallest 3 high door")
    (found,) = hit.ranges
    assert [holder.build_id for holder in found.holders] == [family_id]
    assert found.volume == VolumeRange(minimum=10, maximum=None)
    for text in (
        "5x3 door",
        "creator:Alice 5x3",
        "door_width:5 door_height:3 volume<=30",
        "door 5x3 volume:[30 TO 40]",
    ):
        (hit,) = await search(text)
        assert hit.opening == (5, 3, 1)
        assert [found.volume for found in hit.ranges] == [VolumeRange(30, 30)]
    # Another height, a creator who wins no size, a volume no winner has, and a volume
    # without a size don't match.
    for text in ("5x4 door", "creator:Bob", "5x3 door volume<30", "door volume<=30", "criterion:fastest 5x3"):
        assert not await search(text), text

    async with sessions() as session:
        loader = SearchProjectionLoader(session)
        build_projection = await loader.load("build", str(family_id))
        assert build_projection is not None
        await SearchProjectionRepository(session).replace(build_projection)
        projection = await loader.load("record", f"record:{smallest.record_id}")
        assert projection is not None
        assert projection.document_data["holder_metrics"] == {str(family_id): dict(measurements)}

    async with build_edit_session(sessions) as session:
        family = await session.get(Door, family_id)
        assert family is not None
        family.scaling = ExpandableDoor(
            document().model_copy(
                update={
                    "branches": (document().branches[0].model_copy(update={"volume": "100n"}),),
                }
            )
        )
    async with factory() as uow:
        assert await uow.record_queries.get_in_scope(smallest.record_id, "all_time") == result
    await computation(actor=AnonymousActor()).rebuild(kinds=(BuildKind.DOOR,))
    async with factory() as uow:
        listing = [listed.record for listed in (await uow.record_queries.list_published_records(page_size=20)).items]
        replacement = next(r for r in listing if r.criterion is RecordCriterion.SMALLEST)
        assert replacement.record_id == smallest.record_id
        assert replacement.holder_build_ids == (fixed_id,)
    span = await records.span(link.record_id)
    assert span is not None
    winners = {
        width: held.region.holder_ids
        for held in span.openings.regions
        for width in (5, 6, 7)
        if held.region.contains((width, 3, 1))
    }
    assert winners == {5: (family_id,), 6: (fixed_id,), 7: (family_id,)}
    # Explicitly requesting a large size creates only that category, using the new source facts.
    owner = UserActor(account_id=1, is_bot_owner=True)
    service = RecordService(
        computation(actor=owner),
        permissions=PermissionService(uow_factory=factory),
        uow_factory=factory,
        actor=owner,
    )
    await service.lookup_or_materialize(CategoryIdentity(DoorShape("9999x3", "Door")))
    await computation(actor=WorkerActor(worker_name="test-worker")).process_queue()
    async with factory() as uow:
        listing = [listed.record for listed in (await uow.record_queries.list_published_records(page_size=20)).items]
        # Only the family competes at 9999x3, and it has no completion date, so "first" has no result.
        assert len(listing) == 2 * len(RecordCriterion) - 1
        large = next(
            r for r in listing if r.criterion is RecordCriterion.SMALLEST and "9999x3" in r.name.formal.first_line
        )
        assert large.holder_build_ids == (family_id,)
        detail = await uow.record_queries.get_in_scope(large.record_id, "all_time")
        assert detail is not None
        assert detail.result.measurements[detail.holder_build_ids[0]]["volume"] == 999900

    # Without an expandable door, nobody describes the span; its page keeps the last winners.
    async with build_edit_session(sessions) as session:
        family = await session.get(Door, family_id)
        assert family is not None
        family.scaling = None
    await computation(actor=AnonymousActor()).rebuild(kinds=(BuildKind.DOOR,))
    span = await records.span(link.record_id)
    assert span is not None
    assert span.retired
    assert not await search("smallest 3 high door")
    assert span.openings.regions
