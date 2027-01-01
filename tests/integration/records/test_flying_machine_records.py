from datetime import UTC, datetime
from functools import partial
from unittest.mock import create_autospec

import anyio
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.application.queries import BuildListSort
from squid.core.builds.domain import BuildKind, BuildListFilters, BuildStatus
from squid.core.builds.models import FlyingMachine, FlyingMachineMode
from squid.core.pagination import FIRST_PAGE
from squid.core.records.application import RecordComputationService
from squid.core.records.application.queries import PublicRecordQueryService, RecordBuildReader
from squid.core.records.application.read_models import RecordListFilters
from squid.core.records.domain import RecordCriterion
from squid.core.schematics.domain.flight import Flight, MovementMode
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER


async def test_a_two_way_machine_also_holds_one_way_records(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        await session.flush()

        def machine(width: int, *modes: MovementMode) -> FlyingMachine:
            return FlyingMachine(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                width=width,
                height=2,
                depth=2,
                completion_at=Instant(datetime(2020, 1, 1, tzinfo=UTC)),
                mode_rows=[FlyingMachineMode.from_mode(mode) for mode in modes],
            )

        two_way = machine(2, MovementMode((1, 0, 0), 10, pinhole_size=1), MovementMode((-1, 0, 0), 16, pinhole_size=4))
        bigger = machine(3, MovementMode((1, 0, 0), 10))
        fastest = machine(9, MovementMode((0, 0, 3), 12))
        session.add_all([two_way, bigger, fastest])
        await session.flush()
        two_way_id, fastest_id = two_way.id, fastest.id
        # Kept out of records, so only the builds listing has them.
        others = [
            machine(5, *(MovementMode(way, 10, pinhole_size=pinhole) for way in ways))
            for pinhole, ways in (
                (None, ((1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1))),
                (3, ((1, 0, 0), (-1, 0, 0))),
                (None, ((0, 2, 0), (0, -1, 0))),
                (None, ((2, 0, -2), (-1, 0, 1))),
                (None, ((1, 1, 0),)),
            )
        ]
        for other in others:
            other.record_eligible = False
        others[0].piston_count, others[1].piston_count = 12, 3
        two_way.piston_count = 2
        session.add_all(others)
        await session.flush()
        flown = {build.id: build.modes for build in (two_way, bigger, fastest, *others)}

    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    # Saving the builds queued them, so the worker computes them without a full rebuild.
    service = RecordComputationService(
        uow_factory=factory, actor=TEST_WORKER.effective, compute_limiter=anyio.CapacityLimiter(1)
    )
    await service.process_queue()

    assert (
        await PublicRecordQueryService(
            create_autospec(RecordBuildReader, instance=True), uow_factory=factory
        ).build_categories(two_way_id)
        == ()
    )
    async with factory() as uow:
        page = await uow.record_queries.list_published_records(page_size=50)
    found = {
        listed.record.name.inline: (listed.record.holder_build_ids, listed.record.metrics["speed"].display)
        for listed in page.items
        if listed.record.criterion is not RecordCriterion.FRONTIER
    }
    assert found == {
        "Smallest Horizontal Flying Machine": ((two_way_id,), "2 b/s"),
        "Fastest Horizontal Flying Machine": ((fastest_id,), "5 b/s"),
        "Smallest 2-way Horizontal Flying Machine": ((two_way_id,), "1.25 b/s"),
        "Fastest 2-way Horizontal Flying Machine": ((two_way_id,), "1.25 b/s"),
    }
    # The middle machine is bigger than the smallest one and no faster.
    assert {
        listed.record.category.shape.orientation: [(p.volume, p.timings, p.holder_ids) for p in frontier.points]
        for listed in page.items
        if (frontier := listed.record.result.frontier) is not None
    } == {
        Flight.HORIZONTAL: [(8, (10,), (two_way_id,)), (36, (4,), (fastest_id,))],
        Flight.HORIZONTAL_2_WAY: [(8, (16,), (two_way_id,))],
    }

    async with factory() as uow:
        for flight in Flight:
            paces = {id_: Flight.paces(modes) for id_, modes in flown.items()}
            selector, listed = FIRST_PAGE, list[int]()
            while True:
                builds = await uow.build_queries.list_page(
                    statuses=frozenset({BuildStatus.APPROVED}),
                    filters=BuildListFilters(flight=flight),
                    sort=BuildListSort.FASTEST_FLIGHT,
                    selector=selector,
                    page_size=2,
                )
                listed += [build.id for build in builds.items]
                if builds.next is None:
                    break
                selector = builds.next.selector()
            # Ties go by the newest build.
            assert listed == sorted(
                (id_ for id_ in paces if flight in paces[id_]), key=lambda id_: (paces[id_][flight], -id_)
            )

        pinholes = await uow.build_queries.list_page(
            statuses=frozenset({BuildStatus.APPROVED}),
            filters=BuildListFilters(flight=Flight.HORIZONTAL_2_WAY),
            sort=BuildListSort.SMALLEST_PINHOLE,
            page_size=50,
        )
        # The two-way machine needs 4 open cells to come back, more than the other's 3. Unmeasured ones are last.
        assert [build.id for build in pinholes.items] == [others[1].id, two_way_id, others[0].id]

        counted = await uow.build_queries.list_page(
            statuses=frozenset({BuildStatus.APPROVED}),
            filters=BuildListFilters(measurements=(("piston_count", 3, None),)),
            sort=BuildListSort.FEWEST_PISTONS,
            page_size=50,
        )
        assert [build.id for build in counted.items] == [others[1].id, others[0].id]
        few = RecordListFilters(measurements=(("piston_count", None, 2),))
        assert {
            listed.record.holder_build_ids
            for listed in (await uow.record_queries.list_published_records(filters=few, page_size=50)).items
            if listed.record.criterion is not RecordCriterion.FRONTIER
        } == {(two_way_id,)}

        horizontal, two_way_only = Flight.HORIZONTAL, Flight.HORIZONTAL_2_WAY
        fast = RecordListFilters(measurements=(("speed", 2, None),))
        # The holder flies at 2 b/s one way, but the slower way back counts for the 2-way record.
        assert {
            listed.record.category.shape.orientation
            for listed in (await uow.record_queries.list_published_records(filters=fast, page_size=50)).items
        } == {horizontal.value}
        for listed in page.items:
            search = listed.record.category.search({}, trapdoor_id=None)
            assert search is not None
            builds = await uow.build_queries.list_page(
                statuses=frozenset({BuildStatus.APPROVED}), filters=search.filters, page_size=50
            )
            assert search.flight is not None
            assert {build.id for build in builds.items} == {
                id_ for id_, modes in flown.items() if search.flight in Flight.paces(modes)
            }
            measured = await uow.build_queries.measured(search.filters)
            assert {build.id: build.time for build in measured.builds} == {
                build.id: pytest.approx(float(Flight.paces(flown[build.id])[search.flight]))
                for build in (two_way, bigger, fastest)
                if search.flight in Flight.paces(flown[build.id])
            }
        choices = await uow.record_queries.record_category_choices(
            filters=RecordListFilters(build_kinds=(BuildKind.FLYING_MACHINE,))
        )
        offered = await uow.build_queries.tag_choices(
            frozenset({BuildStatus.APPROVED}), None, BuildListFilters(categories=(BuildKind.FLYING_MACHINE,))
        )
        assert choices.flights == (horizontal, two_way_only)
        assert offered.flights == tuple(
            flight for flight in Flight if any(flight in Flight.paces(m) for m in flown.values())
        )
