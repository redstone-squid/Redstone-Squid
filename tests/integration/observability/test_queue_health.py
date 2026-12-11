"""Queue-health labels and claim/backoff counts against the migrated schema."""

from functools import partial
from logging import WARNING

import pytest
from pytest_mock import MockerFixture
from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.worker import queue_health
from squid.worker.queue_health import QUEUE_HEALTH_STATEMENT, PostgresQueueHealthMonitor
from tests.support.database import TEST_WORKER
from tests.support.unit_of_work import transact

EXPECTED_QUEUES = {
    "discord_sync",
    "domain_events.build_embeddings",
    "domain_events.core",
    "domain_events.discord",
    "notification_deliveries",
    "record_recomputation",
    "door_range_recomputation",
    "schematic_jobs",
    "schematic_renders",
    "search_embeddings",
    "search_projections",
    "submission_finalization",
}


async def _health(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, Row[str, int, int, int, int]]:
    async with session_factory() as session:
        return {row.queue: row for row in (await session.execute(QUEUE_HEALTH_STATEMENT)).all()}


async def test_every_queue_reports_including_consumers_with_no_outstanding_work(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A registered consumer with an empty delivery table still reports zero."""
    health = await _health(migrated_session_factory)
    assert set(health) == EXPECTED_QUEUES
    assert health["domain_events.build_embeddings"].dead_letters == 0
    # This queue has no dead-letter state but must still report the same series.
    assert health["record_recomputation"].dead_letters == 0


async def test_a_claim_moves_a_queue_from_ready_to_in_flight(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        await session.execute(text("INSERT INTO discord_sync_queue (resource_kind, source_key) VALUES ('build', '1')"))
    before = (await _health(migrated_session_factory))["discord_sync"]
    assert (before.ready, before.in_flight) == (1, 0)

    await transact(
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        lambda uow: uow.reconciliation.claim(limit=10),
        commit=True,
    )

    after = (await _health(migrated_session_factory))["discord_sync"]
    assert (after.ready, after.in_flight) == (0, 1)


async def test_a_backed_off_row_is_neither_ready_nor_in_flight(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A retry waiting for its availability deadline is neither ready, in flight, nor dead-lettered."""
    async with migrated_session_factory.begin() as session:
        await session.execute(text("INSERT INTO discord_sync_queue (resource_kind, source_key) VALUES ('build', '1')"))
    queue = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    (job,) = await transact(queue, lambda uow: uow.reconciliation.claim(limit=10), commit=True)
    await transact(queue, lambda uow: uow.reconciliation.fail(job, "boom", max_attempts=8), commit=True)

    row = (await _health(migrated_session_factory))["discord_sync"]
    assert (row.ready, row.in_flight, row.dead_letters) == (0, 0, 0)


async def test_record_recompute_monitor_warns_during_backoff(
    migrated_session_factory: async_sessionmaker[AsyncSession], mocker: MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    async with migrated_session_factory.begin() as session:
        await session.execute(
            text("""
            INSERT INTO record_recompute_queue
                (scope_key, build_kind, target, reasons, attempts, available_at)
            VALUES ('door', 'door', 'kind', '["requested"]', 3, now() + interval '1 hour')
            ON CONFLICT (scope_key) DO UPDATE
                SET attempts = excluded.attempts, available_at = excluded.available_at
        """)
        )
    gauge = mocker.patch.object(queue_health, "record_gauge")
    monitor = PostgresQueueHealthMonitor(migrated_session_factory)
    telemetry = mocker.patch.object(queue_health, "active_telemetry", return_value=None)

    with caplog.at_level(WARNING, logger=queue_health.__name__):
        await monitor.record()
        assert all(call.args[0] != "squid.search.missing_current_records" for call in gauge.call_args_list)
        telemetry.return_value = mocker.Mock()
        await monitor.record()
        gauge.assert_any_call("squid.search.missing_current_records", 0)

    gauge.assert_any_call("squid.records.pending_recompute_max_attempts", 3)
    assert sum("Record refresh queue is stalled" in message for message in caplog.messages) == 1
