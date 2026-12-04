"""Publish an interior door record and replay the same recomputation."""

from datetime import UTC, datetime
from functools import partial
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, AnonymousActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Door
from squid.core.events.models import DomainEvent
from squid.core.notifications.domain import NotificationMessage, SubscriptionKind
from squid.core.notifications.models import InboxNotification, NotificationProfile, NotificationSubscription
from squid.core.persistence.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.records.application import RecordComputationService
from squid.core.records.domain import BuildKind, RecordCriterion
from tests.support.build_edits import build_edit_session


async def test_frontier_gain_displaces_two_points_and_replay_is_silent(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    completed = datetime(2024, 1, 1, tzinfo=UTC)
    async with build_edit_session(sessions) as session:
        owner = Account()
        session.add(owner)
        await session.flush()
        builds = [
            Door(
                submitter_account_id=owner.id,
                submission_status=BuildStatus.PENDING if volume == 85 else BuildStatus.APPROVED,
                orientation="Door",
                door_width=3,
                door_height=3,
                width=volume,
                height=1,
                depth=1,
                normal_opening_time=opening,
                completion_at=Instant(completed.replace(year=2020 + index)),
            )
            for index, (volume, opening) in enumerate(((80, 12), (90, 10), (120, 8), (160, 6), (85, 7)))
        ]
        session.add_all(builds)
        await session.flush()
        winner = builds[-1].id

    factory = partial(SqlAlchemyUnitOfWork, sessions)
    service = RecordComputationService(uow_factory=factory)
    rebuild = partial(service.rebuild, kinds=(BuildKind.DOOR,), context=ActingContext.direct(AnonymousActor()))
    await rebuild()
    async with factory() as uow:
        listed = (await uow.records.list_published_records(page_size=50)).items
        record_id = next(r.title_id for r in listed if r.criterion is RecordCriterion.FRONTIER)
    async with build_edit_session(sessions) as session:
        build = await session.get(Door, winner)
        assert build is not None
        build.submission_status = BuildStatus.APPROVED
        session.add_all(
            [
                NotificationProfile(account_id=owner.id, web_enabled=True),
                NotificationSubscription(
                    account_id=owner.id, kind=SubscriptionKind.RECORD, record_id=record_id, record_scope="all_time"
                ),
            ]
        )
    await service.process_queue(context=ActingContext.worker("test-frontier"))
    replay = await rebuild()
    assert replay.changed == 0
    async with factory() as uow:
        record = await uow.records.get_latest_record(record_id)
        ledger = await uow.records.list_ledger(record_id)
    assert record is not None
    assert record.frontier is not None
    assert [point.volume for point in record.frontier.points] == [80, 85, 160]
    assert [p.volume for p in record.frontier_history if p.held_until == completed] == [90, 120]
    assert [[p.volume for p in state.frontier.points] for state in ledger if state.frontier] == [
        [80, 90, 120, 160],
        [80, 85, 160],
    ]
    assert {entrant.volume for entrant in ledger[-1].frontier_candidates} == {80, 85, 160}
    async with sessions() as session:
        events = (
            await session.scalars(select(DomainEvent).where(DomainEvent.event_type == "record_run.published"))
        ).all()
    changes = [
        change
        for event in events
        for change in cast(list[dict[str, Any]], event.payload["changes"])
        if isinstance(change, dict) and change.get("record_id") == record_id
    ]
    assert len(changes) == 1
    (gain,) = changes[0]["frontier_gains"]
    assert (gain["build_id"], gain["kind"], gain["point"]["volume"]) == (winner, "improved", 85)
    assert [p["volume"] for p in gain["displaced"]] == [90, 120]

    for _attempt in range(2):
        async with factory() as uow:
            for event in events:
                await uow.notifications.materialize(event)
            await uow.commit()
    async with sessions() as session:
        notice = (
            await session.scalars(select(InboxNotification).where(InboxNotification.account_id == owner.id))
        ).one()
        message = NotificationMessage.from_payload(notice.kind, notice.payload)
    assert message.build is not None
    assert message.build.id == winner
    (announced_record,) = message.records
    assert announced_record.id == record_id
    (announced_gain,) = announced_record.frontier_gains
    assert announced_gain.point.volume == 85
    assert [point.volume for point in announced_gain.displaced] == [90, 120]


async def test_frontier_inspection_and_revival_keep_achievement_identity(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions)
    service = RecordComputationService(uow_factory=factory)
    ctx = ActingContext.direct(AnonymousActor())
    rebuild = partial(service.rebuild, kinds=(BuildKind.DOOR,), context=ctx)
    async with build_edit_session(sessions) as session:
        owner = Account()
        session.add(owner)
        await session.flush()
        door = Door(
            submitter_account_id=owner.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            version_spec="Bedrock",
            door_width=2,
            door_height=2,
            width=10,
            height=2,
            depth=2,
            normal_opening_time=8,
            completion_at=Instant(datetime(2021, 1, 1, tzinfo=UTC)),
        )
        session.add(door)
        await session.flush()
        build_id = door.id
    await rebuild()
    async with factory() as uow:
        listed = (await uow.records.list_published_records(page_size=50)).items
        record_id = next(r.title_id for r in listed if r.criterion is RecordCriterion.FRONTIER)
        stored = await uow.records.stored_record(record_id)
    assert stored is not None
    assert stored.category_key.endswith(":bedrock")
    async with build_edit_session(sessions) as session:
        door = await session.get(Door, build_id)
        assert door is not None
        door.width = 9
    inspection = await service.inspect(stored, context=ctx)
    async with factory() as uow:
        assert await uow.records.stored_record(record_id, "up_to_date") is None
    assert inspection.published_holder_ids == inspection.computed_holder_ids
    assert not inspection.matches
    assert inspection.published_frontier is not None
    assert inspection.computed_frontier is not None
    assert inspection.published_frontier.points[0].volume == 40
    assert inspection.computed_frontier.points[0].volume == 36
    await rebuild()
    for status in (BuildStatus.REJECTED, BuildStatus.APPROVED):
        async with build_edit_session(sessions) as session:
            door = await session.get(Door, build_id)
            assert door is not None
            door.submission_status = status
        await rebuild()
    async with factory() as uow:
        ledger = await uow.records.list_ledger(record_id)
    assert [s.retired for s in ledger] == [False, False, True, False]
    async with sessions() as session:
        ordered = (
            await session.scalars(
                select(DomainEvent).where(DomainEvent.event_type == "record_run.published").order_by(DomainEvent.id)
            )
        ).all()
    assert ordered[-1].payload["baseline"] is False
    changes = cast(list[dict[str, Any]], ordered[-1].payload["changes"])
    (returned,) = [change for change in changes if change["record_id"] == record_id]
    assert returned["frontier_gains"][0]["kind"] == "restored"
