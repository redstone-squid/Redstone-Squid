"""Durable provenance across transaction, queue and worker boundaries."""

from functools import partial
from typing import ClassVar
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant, TimeDelta

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.actors import ActingContext, UserActor
from squid.core.events.application import DomainEventService
from squid.core.events.dispatcher import DomainEventRunner
from squid.core.events.models import DomainEvent
from squid.core.persistence.provenance import WorkActivity, bind_work_attribution
from squid.core.work_activity import WORK_ACTIVITY_RETENTION, purge_work_activity
from squid.core.worker_context import worker_execution
from tests.support.database import TEST_WORKER, acting_as


class Fact:
    event_type: ClassVar[str] = "test.cause"
    schema_version: ClassVar[int] = 1
    aggregate_kind: ClassVar[str] = "test"
    aggregate_id: int = 42

    def payload(self) -> dict[str, object]:
        return {}


async def test_worker_effect_traces_to_impersonated_request_after_acknowledgement(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    context = ActingContext(UserActor(account_id=12), UserActor(account_id=34), session_id=uuid4())
    async with migrated_session_factory.begin() as session:
        await session.execute(text("INSERT INTO domain_event_consumers (name) VALUES ('audit_test')"))

    requesting = acting_as(factory, context)
    async with requesting() as uow:
        await uow.emit(Fact())
        await uow.commit()
    async with requesting() as uow:
        await uow.emit(Fact())

    async def publish_followup(_event: DomainEvent, attempt: ActingContext) -> None:
        async with acting_as(factory, attempt)() as uow:
            await uow.emit(Fact())
            await uow.commit()

    def events(run: ActingContext) -> DomainEventService:
        return DomainEventService(uow_factory=acting_as(factory, run), actor=run.effective)

    runner = DomainEventRunner(events, "audit_test", {"test.cause": (publish_followup,)})
    await runner.process_batch(ActingContext.worker("dispatcher"), limit=1)

    async with migrated_session_factory() as session:
        (effect,) = (
            await session.scalars(
                select(WorkActivity).where(
                    WorkActivity.relation == "domain_events",
                    WorkActivity.effective == "worker:events.audit_test.test.cause",
                )
            )
        ).all()
        history = (
            (await session.execute(text("SELECT * FROM trace_work_activity(:id)"), {"id": effect.id})).mappings().all()
        )
        assert [row["transition"] for row in history] == ["insert", "claim", "insert"]
        assert history[0]["operator"] == "account:12"
        assert history[0]["effective"] == "account:34"
        assert history[0]["invocation_id"] == context.invocation_id
        assert history[0]["impersonation_session_id"] == context.session_id
        assert history[1]["operator"] == "worker:dispatcher"
        assert history[1]["acquired_claim"] == history[2]["parent_claim"]
        assert history[1]["invocation_id"] != effect.invocation_id
        assert history[2]["impersonation_session_id"] is None
        assert await session.scalar(text("SELECT count(*) FROM domain_events WHERE event_type = 'test.cause'")) == 2
        assert (
            await session.scalar(
                text(
                    "SELECT count(*) FROM domain_event_deliveries WHERE event_id = :event_id AND consumer = 'audit_test'"
                ),
                {"event_id": history[0]["item"]["event_id"]},
            )
            == 0
        )
        assert await session.scalar(text("SELECT nullif(current_setting('squid.work_attribution', true), '')")) is None


async def test_retried_coalesced_work_retains_both_requests_and_claims(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    first = ActingContext.direct(UserActor(account_id=1))
    second = ActingContext.direct(UserActor(account_id=2))
    enqueue = text("SELECT upsert_discord_sync_request('build', :key, 'refresh')")
    for request in (first, second):
        async with migrated_session_factory.begin() as session:
            await bind_work_attribution(session, request)
            await session.execute(enqueue, {"key": "42"})

    for attempt in range(2):
        token = uuid4()
        with worker_execution("discord.reconciliation") as execution:
            async with migrated_session_factory.begin() as session:
                await bind_work_attribution(session, execution)
                await session.execute(
                    text(
                        "UPDATE discord_sync_queue SET claim_token = :token, claimed_at = now() WHERE source_key = '42'"
                    ),
                    {"token": token},
                )
        with worker_execution("discord.reconciliation", token) as execution:
            async with migrated_session_factory.begin() as session:
                await bind_work_attribution(session, execution)
                if attempt == 0:
                    await session.execute(
                        text(
                            "UPDATE discord_sync_queue SET claim_token = NULL, claimed_at = NULL WHERE source_key = '42'"
                        )
                    )
                else:
                    await session.execute(enqueue, {"key": "43"})
                    await session.execute(text("DELETE FROM discord_sync_queue WHERE source_key = '42'"))

    async with migrated_session_factory() as session:
        activity = await session.scalar(
            text("SELECT max(id) FROM work_activity WHERE relation = 'discord_sync_queue' AND transition = 'insert'")
        )
        rows = (
            (await session.execute(text("SELECT * FROM trace_work_activity(:activity)"), {"activity": activity}))
            .mappings()
            .all()
        )
    assert [row["effective"] for row in rows[:2]] == ["account:1", "account:2"]
    assert [row["invocation_id"] for row in rows[:2]] == [first.invocation_id, second.invocation_id]
    claims = [row for row in rows if row["transition"] == "claim"]
    assert len(claims) == 2
    assert claims[0]["acquired_claim"] != claims[1]["acquired_claim"]
    assert rows[-1]["parent_claim"] == claims[1]["acquired_claim"]


@pytest.mark.parametrize("batch_size", [0, -1])
async def test_purge_rejects_an_invalid_batch_before_opening_a_transaction(batch_size: int) -> None:
    factory = Mock()
    with pytest.raises(ValueError, match="batch size must be positive"):
        await purge_work_activity(factory, actor=TEST_WORKER.effective, batch_size=batch_size)
    factory.assert_not_called()


async def test_purge_removes_only_activity_past_retention(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    expired = Instant.now() - WORK_ACTIVITY_RETENTION - TimeDelta(hours=1)
    async with migrated_session_factory.begin() as session:
        await session.execute(
            insert(WorkActivity),
            [
                {"relation": "test.retention", "item": {"id": index}, "transition": "insert", "occurred_at": when}
                for index, when in enumerate((expired, expired, expired, Instant.now()))
            ],
        )

    # A batch smaller than the backlog makes the purge loop.
    deleted = await purge_work_activity(
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        actor=TEST_WORKER.effective,
        batch_size=2,
    )

    async with migrated_session_factory() as session:
        kept = (await session.scalars(select(WorkActivity.item).where(WorkActivity.relation == "test.retention"))).all()
    assert deleted >= 3
    assert kept == [{"id": 3}]
