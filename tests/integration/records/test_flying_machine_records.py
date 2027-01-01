from datetime import UTC, datetime
from functools import partial
from unittest.mock import create_autospec

import anyio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import FlyingMachine, FlyingMachineMode
from squid.core.records.application import RecordComputationService
from squid.core.records.application.queries import PublicRecordQueryService, RecordBuildReader
from squid.core.schematics.domain.flight import MovementMode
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

        two_way = machine(2, MovementMode((1, 0, 0), 10), MovementMode((-1, 0, 0), 16))
        bigger = machine(3, MovementMode((1, 0, 0), 10))
        fastest = machine(9, MovementMode((0, 0, 3), 12))
        session.add_all([two_way, bigger, fastest])
        await session.flush()
        two_way_id, fastest_id = two_way.id, fastest.id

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
    }
    assert found == {
        "Smallest Horizontal Flying Machine": ((two_way_id,), "2 b/s"),
        "Fastest Horizontal Flying Machine": ((fastest_id,), "5 b/s"),
        "Smallest 2-way Horizontal Flying Machine": ((two_way_id,), "1.25 b/s"),
        "Fastest 2-way Horizontal Flying Machine": ((two_way_id,), "1.25 b/s"),
    }
