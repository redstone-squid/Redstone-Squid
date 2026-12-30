"""Transaction-level account merge semantics across persistence contexts."""

import uuid
from functools import partial

import anyio
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.errors import AccountNotFoundError
from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildStatus
from squid.core.builds.form import SubmissionOrigin
from squid.core.builds.models import Utility
from squid.core.collections.models import BuildFavourite
from squid.core.errors import DataIntegrityError
from squid.core.events.models import DomainEvent
from squid.core.notifications.domain import (
    NotificationKind,
)
from squid.core.notifications.models import (
    InboxNotification,
    NotificationDeliveryRecord,
)
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.voting.models import PollSchedule, PollTimeZone
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.database import TEST_WORKER


@pytest.mark.parametrize(
    "corruption",
    ["wrong_prefix", "incompatible_collision"],
)
async def test_late_notification_integrity_failure_rolls_back_earlier_merge_phases(
    migrated_session_factory: async_sessionmaker[AsyncSession],
    corruption: str,
) -> None:
    accounts = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    survivor = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    absorbed = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    assert survivor.id is not None
    assert absorbed.id is not None
    draft_id = uuid.UUID("f0000000-0000-4000-8000-000000000001")
    seeded_at = Instant.now()

    async with build_edit_session(migrated_session_factory) as session:
        session.add(
            SubmissionDraft(
                id=draft_id,
                owner_account_id=absorbed.id,
                schema_id="build_submission.v1",
                schema_revision=1,
                category="other",
                origin=SubmissionOrigin.WEB,
                expires_at=seeded_at.add(days=1, days_assumed_24h_ok=True),
            )
        )
        event = DomainEvent(event_type="build.confirmed", aggregate_kind="build", aggregate_id=99)
        session.add(event)
        await session.flush()
        notification = InboxNotification(
            account_id=absorbed.id,
            event_id=event.id,
            source_key=(
                f"event:{event.id + 999}:owner:{absorbed.id}"
                if corruption == "wrong_prefix"
                else f"event:{event.id}:owner:{absorbed.id}"
            ),
            kind=NotificationKind.BUILD_CONFIRMED,
            payload={"build_id": 99},
            web_visible=True,
        )
        session.add(notification)
        await session.flush()
        if corruption == "incompatible_collision":
            session.add(
                InboxNotification(
                    account_id=survivor.id,
                    event_id=event.id,
                    source_key=f"event:{event.id}:owner:{survivor.id}",
                    kind=NotificationKind.BUILD_CONFIRMED,
                    payload={"build_id": 100},
                    web_visible=True,
                )
            )

    # Notification validation runs after draft ownership moves; failure must undo those earlier writes too.
    with pytest.raises(DataIntegrityError, match=r"source key|incompatible"):
        await transact(
            accounts,
            lambda uow: uow.accounts.merge(surviving_account_id=survivor.id, absorbed_account_id=absorbed.id),
            commit=True,
        )

    async with migrated_session_factory() as session:
        owner_id = await session.scalar(select(SubmissionDraft.owner_account_id).where(SubmissionDraft.id == draft_id))
        remaining_accounts = set(await session.scalars(select(Account.id)))
    assert owner_id == absorbed.id
    assert {survivor.id, absorbed.id} <= remaining_accounts


async def test_no_collision_notification_and_delivery_move_together_at_merge_commit(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    accounts = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    survivor = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    absorbed = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    assert survivor.id is not None
    assert absorbed.id is not None
    async with build_edit_session(migrated_session_factory) as session:
        event = DomainEvent(event_type="build.confirmed", aggregate_kind="build", aggregate_id=42)
        session.add(event)
        await session.flush()
        notification = InboxNotification(
            account_id=absorbed.id,
            event_id=event.id,
            source_key=f"event:{event.id}:owner:{absorbed.id}",
            kind=NotificationKind.BUILD_CONFIRMED,
            payload={"build_id": 42},
            web_visible=True,
        )
        session.add(notification)
        await session.flush()
        session.add(NotificationDeliveryRecord(notification_id=notification.id, account_id=absorbed.id))

    await transact(
        accounts,
        lambda uow: uow.accounts.merge(surviving_account_id=survivor.id, absorbed_account_id=absorbed.id),
        commit=True,
    )

    async with migrated_session_factory() as session:
        merged_notification = (await session.scalars(select(InboxNotification))).one()
        merged_delivery = (await session.scalars(select(NotificationDeliveryRecord))).one()
    assert merged_notification.account_id == survivor.id
    assert merged_notification.source_key == f"event:{event.id}:owner:{survivor.id}"
    assert merged_delivery.notification_id == merged_notification.id
    assert merged_delivery.account_id == survivor.id


async def test_simultaneous_reversed_merges_lock_in_one_order_and_choose_one_winner(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    accounts = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    first = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    second = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    assert first.id is not None
    assert second.id is not None
    outcomes: list[tuple[str, int]] = []

    async def merge(survivor_id: int, absorbed_id: int) -> None:
        try:
            await transact(
                accounts,
                lambda uow: uow.accounts.merge(surviving_account_id=survivor_id, absorbed_account_id=absorbed_id),
                commit=True,
            )
        except AccountNotFoundError as exc:
            outcomes.append(("missing", -1 if exc.account_id is None else exc.account_id))
        else:
            outcomes.append(("merged", survivor_id))

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(merge, first.id, second.id)
        tasks.start_soon(merge, second.id, first.id)

    assert sorted(kind for kind, _ in outcomes) == ["merged", "missing"]
    async with migrated_session_factory() as session:
        remaining_ids = tuple(await session.scalars(select(Account.id).where(Account.id.in_((first.id, second.id)))))
    assert len(remaining_ids) == 1
    assert outcomes.count(("merged", remaining_ids[0])) == 1


async def test_merge_unions_favourites_at_their_earliest_save_time(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    accounts = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    survivor = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    absorbed = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    first = Instant.parse_iso("2026-01-01T00:00:00Z")
    later = Instant.parse_iso("2026-02-01T00:00:00Z")
    async with build_edit_session(migrated_session_factory) as session:
        shared, moved = [
            Utility(submitter_account_id=survivor.id, submission_status=BuildStatus.APPROVED) for _ in range(2)
        ]
        session.add_all((shared, moved))
        await session.flush()
        session.add_all(
            (
                BuildFavourite(account_id=survivor.id, build_id=shared.id, created_at=later),
                BuildFavourite(account_id=absorbed.id, build_id=shared.id, created_at=first),
                BuildFavourite(account_id=absorbed.id, build_id=moved.id, created_at=later),
            )
        )
    await transact(
        accounts,
        lambda uow: uow.accounts.merge(surviving_account_id=survivor.id, absorbed_account_id=absorbed.id),
        commit=True,
    )
    async with migrated_session_factory() as session:
        rows = await session.scalars(select(BuildFavourite))
        assert {(row.account_id, row.build_id, row.created_at) for row in rows} == {
            (survivor.id, shared.id, first),
            (survivor.id, moved.id, later),
        }


@pytest.mark.parametrize(("own_zone", "kept"), [("Asia/Tokyo", "Asia/Tokyo"), (None, "Europe/Berlin")])
async def test_merge_moves_scheduled_polls_and_keeps_one_time_zone(
    migrated_session_factory: async_sessionmaker[AsyncSession], own_zone: str | None, kept: str
) -> None:
    accounts = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    survivor = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    absorbed = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    assert survivor.id is not None
    assert absorbed.id is not None
    starts = Instant.now().add(hours=1)
    async with migrated_session_factory.begin() as session:
        session.add(PollTimeZone(account_id=absorbed.id, zone="Europe/Berlin"))
        if own_zone is not None:
            session.add(PollTimeZone(account_id=survivor.id, zone=own_zone))
        session.add(
            PollSchedule(
                account_id=absorbed.id,
                discord_id=1,
                guild_id=2,
                channel_id=3,
                starts=starts,
                next_attempt=starts,
                settings={},
            )
        )

    await transact(
        accounts,
        lambda uow: uow.accounts.merge(surviving_account_id=survivor.id, absorbed_account_id=absorbed.id),
        commit=True,
    )

    async with migrated_session_factory() as session:
        zones = (await session.execute(select(PollTimeZone.account_id, PollTimeZone.zone))).all()
        assert [tuple(row) for row in zones] == [(survivor.id, kept)]
        assert (await session.scalars(select(PollSchedule.account_id))).all() == [survivor.id]
