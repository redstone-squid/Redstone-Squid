"""Claim ownership and retry behavior shared by outbox queues.

The migrated schema includes the production triggers on discord_sync_queue, so retries
and acknowledgements are checked together with their effects on render generations."""

from functools import partial
from typing import Any, override

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.sync.application import DiscordReconciliationService, ReconciliationJob
from tests.support.database import TEST_WORKER
from tests.support.unit_of_work import transact


async def _seed_sync_job(session_factory: async_sessionmaker[AsyncSession], source_key: str = "1") -> None:
    async with session_factory.begin() as session:
        await session.execute(
            text("INSERT INTO discord_sync_queue (resource_kind, source_key) VALUES ('build', :key)"),
            {"key": source_key},
        )


async def _count(session_factory: async_sessionmaker[AsyncSession], table: str) -> int:
    async with session_factory() as session:
        return (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()


async def _row(session_factory: async_sessionmaker[AsyncSession], statement: str) -> Any:
    async with session_factory() as session:
        return (await session.execute(text(statement))).one()


async def test_claiming_stamps_a_token_and_completing_removes_the_row(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_sync_job(migrated_session_factory)
    queue = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    (job,) = await transact(queue, lambda uow: uow.reconciliation.claim(limit=10), commit=True)
    assert job.claim_token is not None
    assert await transact(queue, lambda uow: uow.reconciliation.complete(job), commit=True) is True
    assert await _count(migrated_session_factory, "discord_sync_queue") == 0


async def test_a_reclaimed_row_cannot_be_completed_by_the_previous_holder(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_sync_job(migrated_session_factory)
    queue = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    (stale,) = await transact(queue, lambda uow: uow.reconciliation.claim(limit=10), commit=True)

    await _expire_the_claim(migrated_session_factory)
    (fresh,) = await transact(queue, lambda uow: uow.reconciliation.claim(limit=10), commit=True)
    assert fresh.claim_token != stale.claim_token

    assert await transact(queue, lambda uow: uow.reconciliation.complete(stale), commit=True) is False
    assert await _count(migrated_session_factory, "discord_sync_queue") == 1


async def test_a_claimed_row_is_not_handed_to_a_second_worker(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_sync_job(migrated_session_factory)
    queue = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    assert len(await transact(queue, lambda uow: uow.reconciliation.claim(limit=10), commit=True)) == 1
    assert await transact(queue, lambda uow: uow.reconciliation.claim(limit=10), commit=True) == ()


@pytest.mark.parametrize("failed", [False, True])
async def test_requeue_waits_for_inflight_discord_writes_and_keeps_new_generation(
    migrated_session_factory: async_sessionmaker[AsyncSession],
    failed: bool,
) -> None:
    await _seed_sync_job(migrated_session_factory)
    queue = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    (job,) = await transact(queue, lambda uow: uow.reconciliation.claim(limit=1), commit=True)
    async with migrated_session_factory.begin() as session:
        await session.execute(text("SELECT upsert_discord_sync_request('build', '1', 'refresh')"))
    assert not await transact(queue, lambda uow: uow.reconciliation.claim(limit=1), commit=True)
    if failed:
        assert not await transact(queue, lambda uow: uow.reconciliation.fail(job, "retry", max_attempts=1), commit=True)
    else:
        assert not await transact(queue, lambda uow: uow.reconciliation.complete(job), commit=True)
    (next_job,) = await transact(queue, lambda uow: uow.reconciliation.claim(limit=1), commit=True)
    assert next_job.generation > job.generation
    assert next_job.attempts == 0


async def test_a_retry_backs_off_available_at_and_leaves_enqueued_at_alone(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Backoff makes the row temporarily unavailable while preserving a past enqueue timestamp."""
    await _seed_sync_job(migrated_session_factory)
    queue = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    (job,) = await transact(queue, lambda uow: uow.reconciliation.claim(limit=10), commit=True)

    assert await transact(queue, lambda uow: uow.reconciliation.fail(job, "boom", max_attempts=8), commit=True) is False
    attempts, claimed_at, token, backed_off, requested_now = await _row(
        migrated_session_factory,
        "SELECT attempts, claimed_at, claim_token, available_at > now(), enqueued_at <= now() FROM discord_sync_queue",
    )
    assert (attempts, claimed_at, token, backed_off, requested_now) == (1, None, None, True, True)
    # Backed-off work is not ready yet, so a drain right now must not pick it up.
    assert await transact(queue, lambda uow: uow.reconciliation.claim(limit=10), commit=True) == ()


async def test_failing_at_the_attempt_ceiling_dead_letters_the_row(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_sync_job(migrated_session_factory)
    queue = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    (job,) = await transact(queue, lambda uow: uow.reconciliation.claim(limit=10), commit=True)
    # Exercise the ceiling with the current claim token without waiting through seven retries.
    ceiling_job = ReconciliationJob(
        id=job.id,
        resource_kind=job.resource_kind,
        source_key=job.source_key,
        action=job.action,
        generation=job.generation,
        attempts=7,
        claim_token=job.claim_token,
    )

    assert (
        await transact(queue, lambda uow: uow.reconciliation.fail(ceiling_job, "boom", max_attempts=8), commit=True)
        is True
    )
    attempts, claimed_at, token, dead, error = await _row(
        migrated_session_factory,
        "SELECT attempts, claimed_at, claim_token, dead_at IS NOT NULL, last_error FROM discord_sync_queue",
    )
    assert (attempts, claimed_at, token, dead, error) == (8, None, None, True, "boom")
    assert await transact(queue, lambda uow: uow.reconciliation.claim(limit=10), commit=True) == ()


async def _expire_the_claim(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """Age a claim past the visibility timeout without waiting five minutes."""
    async with session_factory.begin() as session:
        await session.execute(text("UPDATE discord_sync_queue SET claimed_at = now() - interval '6 minutes'"))


async def test_service_claim_is_not_published_when_commit_fails(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    class FailingUnitOfWork(SqlAlchemyUnitOfWork):
        @override
        async def commit(self) -> None:
            raise RuntimeError("claim commit failed")

    await _seed_sync_job(migrated_session_factory)
    service = DiscordReconciliationService(
        uow_factory=partial(FailingUnitOfWork, migrated_session_factory, TEST_WORKER)
    )
    with pytest.raises(RuntimeError, match="claim commit failed"):
        await service.claim()

    service = DiscordReconciliationService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    )
    claimed = await service.claim()
    assert len(claimed) == 1
    assert await service.complete(claimed[0])
