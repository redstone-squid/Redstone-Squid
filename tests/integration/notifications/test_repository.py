"""Notification preferences, inbox visibility, and delivery claim ownership against PostgreSQL."""

from collections.abc import AsyncGenerator
from dataclasses import replace
from functools import partial
from uuid import UUID

import anyio
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.bot.notifications_cog import render_delivery
from squid.core.accounts.domain import PRIVACY_NOTICE_VERSION, IdentityProvider
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.events.models import DomainEvent
from squid.core.notifications.domain import (
    InboxListFilters,
    InboxVisibility,
    NotificationCandidate,
    NotificationKind,
    PendingNotificationDelivery,
    SubscriptionKind,
)
from squid.core.notifications.infrastructure.repository import (
    _is_durable_staff_notification_recipient,
)
from squid.core.notifications.models import (
    InboxNotification,
    NotificationDeliveryRecord,
    NotificationProfile,
    NotificationSubscription,
)
from squid.core.pagination import FIRST_PAGE
from squid.core.permissions.domain import BuiltinRoleKeys
from squid.core.permissions.models import (
    PermissionRole,
    PermissionRoleAssignment,
    PermissionRolePattern,
)
from squid.core.persistence.base import Base
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.timeline_models import TimelineTitle
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.database import TEST_WORKER, record_queries
from tests.support.record_categories import stored_category
from tests.support.unit_of_work import transact

_TABLES = [
    Base.metadata.tables["accounts"],
    Base.metadata.tables["account_identities"],
    Base.metadata.tables["account_profiles"],
    # Staff audience discovery reads persistent role assignments and patterns.
    Base.metadata.tables["permission_roles"],
    Base.metadata.tables["permission_role_patterns"],
    Base.metadata.tables["permission_role_assignments"],
    Base.metadata.tables["domain_event_consumers"],
    Base.metadata.tables["domain_events"],
    Base.metadata.tables["domain_event_deliveries"],
    Base.metadata.tables["notification_profiles"],
    # Record follows reference titles and name a scope.
    Base.metadata.tables["versions"],
    Base.metadata.tables["record_categories"],
    Base.metadata.tables["record_timeline_titles"],
    Base.metadata.tables["notification_subscriptions"],
    Base.metadata.tables["notifications"],
    Base.metadata.tables["notification_deliveries"],
]


@pytest.fixture
async def notification_tables(async_engine: AsyncEngine) -> AsyncGenerator[None]:
    async with async_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=_TABLES)
    try:
        yield
    finally:
        async with async_engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all, tables=list(reversed(_TABLES)))


@pytest.fixture
def repository(
    notification_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> UnitOfWorkFactory[SqlAlchemyUnitOfWork]:
    return partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)


async def _seed_delivery(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    consented: bool = True,
    discord_id: int = 123,
    build_id: int = 42,
) -> int:
    async with session_factory.begin() as session:
        account = Account(
            privacy_notice_version=PRIVACY_NOTICE_VERSION if consented else None,
            privacy_notice_acknowledged_at=Instant.now() if consented else None,
        )
        session.add(account)
        await session.flush()
        # The claim reads the DM address from here rather than from the delivery row.
        session.add(AccountIdentity(account_id=account.id, provider=IdentityProvider.DISCORD, subject=str(discord_id)))
        session.add(
            NotificationProfile(
                account_id=account.id,
                web_enabled=True,
                dm_enabled=True,
            )
        )
        event = DomainEvent(
            event_type="build.confirmed",
            aggregate_kind="build",
            aggregate_id=build_id,
        )
        session.add(event)
        await session.flush()
        notification = InboxNotification(
            account_id=account.id,
            event_id=event.id,
            source_key=f"event:{event.id}:account:{account.id}",
            kind=NotificationKind.BUILD_CONFIRMED,
            payload={"build_id": build_id},
            web_visible=True,
        )
        session.add(notification)
        await session.flush()
        delivery = NotificationDeliveryRecord(notification_id=notification.id, account_id=account.id)
        session.add(delivery)
        await session.flush()
        return delivery.id


async def test_delivery_claims_use_uuid_fencing_and_database_attempt_counts(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    delivery_id = await _seed_delivery(async_session_factory)

    claimed = await transact(repository, lambda uow: uow.notifications.claim_deliveries(limit=10), commit=True)

    assert len(claimed) == 1
    assert claimed[0].id == delivery_id
    assert claimed[0].attempts == 0
    assert claimed[0].claim_token is not None
    assert await transact(repository, lambda uow: uow.notifications.complete_delivery(claimed[0]), commit=True) is True
    assert await transact(repository, lambda uow: uow.notifications.complete_delivery(claimed[0]), commit=True) is False


async def test_delivery_batch_returns_each_recipients_details_in_constant_statements(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    expected = {}
    for discord_id in (123, 456, 789):
        delivery_id = await _seed_delivery(async_session_factory, discord_id=discord_id, build_id=discord_id + 1)
        expected[delivery_id] = (discord_id, {"build_id": discord_id + 1})

    with record_queries(async_session_factory) as statements:
        claimed = await transact(repository, lambda uow: uow.notifications.claim_deliveries(limit=10), commit=True)

    assert len(statements) == 2
    assert {delivery.id: (delivery.discord_id, delivery.payload) for delivery in claimed} == expected
    assert all(delivery.kind is NotificationKind.BUILD_CONFIRMED for delivery in claimed)


async def test_concurrent_delivery_claims_are_disjoint(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    expected = {await _seed_delivery(async_session_factory, discord_id=discord_id) for discord_id in (123, 456, 789)}
    claimed: list[PendingNotificationDelivery] = []

    async def claim_one() -> None:
        claimed.extend(await transact(repository, lambda uow: uow.notifications.claim_deliveries(limit=1), commit=True))

    async with anyio.create_task_group() as tasks:
        for _ in expected:
            tasks.start_soon(claim_one)

    assert len(claimed) == len(expected)
    assert {delivery.id for delivery in claimed} == expected
    assert await transact(repository, lambda uow: uow.notifications.claim_deliveries(limit=10), commit=True) == ()


async def test_delivery_retry_and_terminal_failure_release_the_claim(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    delivery_id = await _seed_delivery(async_session_factory)
    (first,) = await transact(repository, lambda uow: uow.notifications.claim_deliveries(limit=1), commit=True)

    assert not await transact(
        repository, lambda uow: uow.notifications.fail_delivery(first, "temporary failure", max_attempts=2), commit=True
    )
    async with async_session_factory.begin() as session:
        row = await session.get(NotificationDeliveryRecord, delivery_id)
        assert row is not None
        assert row.available_at > Instant.now()
        assert (row.claimed_at, row.claim_token, row.dead_at) == (None, None, None)
        assert row.last_error == "temporary failure"
        await session.execute(update(NotificationDeliveryRecord).values(available_at=func.now()))

    (second,) = await transact(repository, lambda uow: uow.notifications.claim_deliveries(limit=1), commit=True)
    assert second.attempts == 1
    assert await transact(
        repository, lambda uow: uow.notifications.fail_delivery(second, "x" * 5000, max_attempts=2), commit=True
    )
    async with async_session_factory() as session:
        row = await session.get(NotificationDeliveryRecord, delivery_id)
        assert row is not None
        assert row.dead_at is not None
        assert (row.claimed_at, row.claim_token, row.last_error) == (None, None, "x" * 4000)
    assert await transact(repository, lambda uow: uow.notifications.claim_deliveries(limit=1), commit=True) == ()


async def test_stale_delivery_cannot_complete_fail_or_suspend_the_current_claim(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_delivery(async_session_factory)
    (current,) = await transact(repository, lambda uow: uow.notifications.claim_deliveries(limit=1), commit=True)
    stale = replace(current, generation=current.generation + 1)

    assert not await transact(repository, lambda uow: uow.notifications.complete_delivery(stale), commit=True)
    assert not await transact(
        repository, lambda uow: uow.notifications.fail_delivery(stale, "stale failure", max_attempts=1), commit=True
    )
    assert not await transact(
        repository, lambda uow: uow.notifications.suspend_dm(stale, "stale forbidden"), commit=True
    )
    async with async_session_factory() as session:
        row = await session.get(NotificationDeliveryRecord, current.id)
        profile = await session.scalar(select(NotificationProfile))
        assert row is not None
        assert profile is not None
        assert row.claim_token == current.claim_token
        assert (row.sent_at, row.dead_at, row.last_error) == (None, None, None)
        assert profile.dm_enabled
    assert await transact(repository, lambda uow: uow.notifications.complete_delivery(current), commit=True)


async def test_delivery_claim_selects_most_recent_discord_identity_and_completes(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    delivery_id = await _seed_delivery(async_session_factory)
    async with async_session_factory.begin() as session:
        account_id = (await session.scalars(select(Account.id))).one()
        # Equal verification times exercise the identity-ID tie-breaker.
        verified_at = Instant.now()
        existing = (await session.scalars(select(AccountIdentity))).one()
        existing.verified_at = verified_at
        session.add(
            AccountIdentity(
                account_id=account_id,
                provider=IdentityProvider.DISCORD,
                subject="456",
                verified_at=verified_at,
            )
        )

    (claimed,) = await transact(repository, lambda uow: uow.notifications.claim_deliveries(limit=10), commit=True)

    assert claimed.id == delivery_id
    assert claimed.discord_id == 456
    assert "was approved." in render_delivery(claimed, None)
    assert await transact(repository, lambda uow: uow.notifications.complete_delivery(claimed), commit=True) is True


async def test_persisted_notification_and_subscription_kinds_round_trip_as_enums(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_delivery(async_session_factory)
    async with async_session_factory.begin() as session:
        account_id = (await session.scalars(select(Account.id))).one()
        session.add(
            NotificationSubscription(
                account_id=account_id,
                kind=SubscriptionKind.CREATOR,
                creator_id=UUID("11111111-1111-1111-1111-111111111111"),
            )
        )

    async with async_session_factory() as session:
        notification_kind = (await session.scalars(select(InboxNotification.kind))).one()
        subscription_kind = (await session.scalars(select(NotificationSubscription.kind))).one()

    assert notification_kind is NotificationKind.BUILD_CONFIRMED
    assert subscription_kind is SubscriptionKind.CREATOR


async def test_forbidden_delivery_suspends_only_the_dm_channel(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_delivery(async_session_factory)
    delivery = (await transact(repository, lambda uow: uow.notifications.claim_deliveries(limit=1), commit=True))[0]

    assert (
        await transact(repository, lambda uow: uow.notifications.suspend_dm(delivery, "forbidden"), commit=True) is True
    )

    async with async_session_factory() as session:
        profile = await session.scalar(select(NotificationProfile))
        assert profile is not None
        assert profile.web_enabled is True
        assert profile.dm_enabled is False
        assert profile.dm_suspended_at is not None
        assert profile.revision == 2


async def test_disabling_dms_cancels_pending_deliveries_without_hiding_the_inbox(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_delivery(async_session_factory)
    async with async_session_factory() as session:
        account_id = (await session.scalars(select(NotificationProfile.account_id))).one()

    preferences = await transact(
        repository,
        lambda uow: uow.notifications.update_preferences(account_id, web_enabled=True, dm_enabled=False),
        commit=True,
    )

    assert preferences is not None
    assert preferences.web_enabled is True
    assert preferences.dm_enabled is False
    async with async_session_factory() as session:
        delivery = await session.scalar(select(NotificationDeliveryRecord))
        notification = await session.scalar(select(InboxNotification))
        assert delivery is not None
        assert delivery.dead_at is not None
        assert notification is not None
        assert notification.web_visible is True


async def test_unfollowing_cancels_only_dms_that_lose_their_last_reason(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    legacy_id = await _seed_delivery(async_session_factory)
    async with async_session_factory.begin() as session:
        account_id = (await session.scalars(select(NotificationProfile.account_id))).one()
        records = [
            TimelineTitle(
                base_title=RecordCriterion.FASTEST,
                build_kind=BuildKind.DOOR,
                edition="Java",
                category_id=await stored_category(session, CategoryIdentity(DoorShape(f"{index}x{index}", "Door"))),
                fingerprint=b"",
            )
            for index in (1, 2)
        ]
        session.add_all(records)
        await session.flush()
        first, second = [
            NotificationSubscription(
                account_id=account_id, kind=SubscriptionKind.RECORD, record_id=record.id, record_scope="all_time"
            )
            for record in records
        ]
        event = DomainEvent(event_type="record_run.activated", aggregate_kind="record_run", aggregate_id=1)
        session.add_all([first, second, event])
        await session.flush()
        candidates = [
            NotificationCandidate(
                account_id=account_id,
                source_key=f"event:{event.id}:record-build:{build_id}:account:{account_id}",
                kind=NotificationKind.RECORD_GAINED,
                payload={"build_id": build_id},
                subscription_ids=follows,
            )
            for build_id, follows in (
                (10, (first.id,)),
                (11, (first.id, second.id)),
                (12, None),
                (13, (first.id,)),
            )
        ]
        async with repository() as uow:
            await uow.notifications._insert_candidates(session, event=event, candidates=candidates[:3])

    async with repository() as uow:
        await uow.notifications.lock_settings(account_id)
        follows_for_edit = await uow.notifications.subscriptions_for_edit(account_id, (first.id,))
        follow = next(row for row in follows_for_edit if row.id == first.id)
        await uow.notifications.save_subscriptions(account_id, (follow,), enabled=False)
        await uow.commit()

    # Simulate an event worker using a match it found just before the unfollow.
    async with async_session_factory.begin() as session, repository() as uow:
        await uow.notifications._insert_candidates(session, event=event, candidates=candidates)
        rows = (
            await session.execute(
                select(NotificationDeliveryRecord, InboxNotification.payload).join(
                    InboxNotification, InboxNotification.id == NotificationDeliveryRecord.notification_id
                )
            )
        ).all()
        by_build = {payload["build_id"]: delivery for delivery, payload in rows}
        assert set(by_build) == {10, 11, 12, 42}
        assert by_build[10].dead_at is not None
        assert by_build[11].subscription_ids == [second.id]
        assert by_build[11].dead_at is None
        assert by_build[12].dead_at is None
        assert by_build[42].id == legacy_id
        assert by_build[42].dead_at is None
        inbox = await session.scalar(
            select(InboxNotification).where(InboxNotification.source_key == candidates[0].source_key)
        )
        assert inbox is not None
        assert inbox.web_visible


async def test_inbox_count_and_both_keyset_directions_share_visibility(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with async_session_factory.begin() as session:
        account = Account(privacy_notice_version=PRIVACY_NOTICE_VERSION, privacy_notice_acknowledged_at=Instant.now())
        session.add(account)
        await session.flush()
        session.add(NotificationProfile(account_id=account.id, web_enabled=True, dm_enabled=False))
        event = DomainEvent(event_type="build.confirmed", aggregate_kind="build", aggregate_id=42)
        session.add(event)
        await session.flush()
        session.add_all(
            InboxNotification(
                account_id=account.id,
                event_id=event.id,
                source_key=f"event:{event.id}:account:{index}",
                kind=NotificationKind.STAFF_BUILD_SUBMITTED if index == 5 else NotificationKind.BUILD_CONFIRMED,
                payload={"build_id": index},
                web_visible=True,
            )
            for index in range(1, 6)
        )

    ordinary = InboxVisibility()
    newest = await transact(
        repository,
        lambda uow: uow.notifications.list_inbox(account.id, selector=FIRST_PAGE, page_size=2, visibility=ordinary),
    )
    assert newest.next is not None
    next_page = newest.next.selector()
    older = await transact(
        repository,
        lambda uow: uow.notifications.list_inbox(account.id, selector=next_page, page_size=2, visibility=ordinary),
    )
    assert older.prev is not None
    prev_page = older.prev.selector()
    newer = await transact(
        repository,
        lambda uow: uow.notifications.list_inbox(account.id, selector=prev_page, page_size=2, visibility=ordinary),
    )

    assert [item.payload["build_id"] for item in newest.items] == [4, 3]
    assert [item.payload["build_id"] for item in older.items] == [2, 1]
    assert [item.payload["build_id"] for item in newer.items] == [4, 3]
    assert await transact(repository, lambda uow: uow.notifications.count_inbox(account.id, visibility=ordinary)) == 4
    assert (
        await transact(
            repository,
            lambda uow: uow.notifications.count_inbox(account.id, visibility=InboxVisibility(include_staff=True)),
        )
        == 5
    )


async def test_unread_filter_and_unread_ids_skip_read_and_newer_items(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with async_session_factory.begin() as session:
        account = Account(privacy_notice_version=PRIVACY_NOTICE_VERSION, privacy_notice_acknowledged_at=Instant.now())
        session.add(account)
        await session.flush()
        session.add(NotificationProfile(account_id=account.id, web_enabled=True, dm_enabled=False))
        event = DomainEvent(event_type="build.confirmed", aggregate_kind="build", aggregate_id=42)
        session.add(event)
        await session.flush()
        rows = [
            InboxNotification(
                account_id=account.id,
                event_id=event.id,
                source_key=f"event:{event.id}:account:{index}",
                kind=NotificationKind.BUILD_CONFIRMED,
                payload={"build_id": index},
                web_visible=True,
                read_at=Instant.now() if index == 2 else None,
            )
            for index in range(1, 5)
        ]
        session.add_all(rows)
        await session.flush()
        ids = [row.id for row in rows]

    ordinary = InboxVisibility()
    unread = await transact(
        repository,
        lambda uow: uow.notifications.list_inbox(
            account.id,
            selector=FIRST_PAGE,
            page_size=10,
            visibility=ordinary,
            filters=InboxListFilters(unread_only=True),
        ),
    )
    assert [item.payload["build_id"] for item in unread.items] == [4, 3, 1]
    assert (
        await transact(
            repository, lambda uow: uow.notifications.count_inbox(account.id, visibility=ordinary, unread_only=True)
        )
        == 3
    )
    assert await transact(
        repository, lambda uow: uow.notifications.unread_ids(account.id, visibility=ordinary, through_id=ids[2])
    ) == [ids[0], ids[2]]


async def test_durable_staff_audience_is_not_implicit_for_owner_or_custom_role_readers(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    del repository
    async with async_session_factory.begin() as session:
        global_admin = PermissionRole(
            slug="global-admin",
            name="Global administrator",
            builtin_key=BuiltinRoleKeys.GLOBAL_ADMIN.value,
        )
        owner = PermissionRole(slug="owner", name="Owner", builtin_key=BuiltinRoleKeys.OWNER.value)
        custom = PermissionRole(slug="submission-reader", name="Submission reader")
        session.add_all((global_admin, owner, custom))
        accounts = [
            Account(privacy_notice_version=PRIVACY_NOTICE_VERSION, privacy_notice_acknowledged_at=Instant.now())
            for _ in range(3)
        ]
        session.add_all(accounts)
        await session.flush()
        session.add(
            PermissionRolePattern(
                role_id=custom.id,
                pattern="build.submission.view_pending",
                mode=1,
            )
        )
        session.add_all(
            PermissionRoleAssignment(role_id=role.id, subject_account_id=account.id)
            for role, account in zip((global_admin, owner, custom), accounts, strict=True)
        )

    async with async_session_factory() as session:
        recipients = tuple(
            (
                await session.scalars(
                    select(Account.id).where(_is_durable_staff_notification_recipient(Account.id)).order_by(Account.id)
                )
            ).all()
        )

    assert recipients == (accounts[0].id,)


@pytest.mark.parametrize("recipient_count", [0, 1, 100])
async def test_durable_staff_audience_discovery_has_constant_query_count(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
    recipient_count: int,
) -> None:
    del repository
    async with async_session_factory.begin() as session:
        role = PermissionRole(
            slug="global-admin",
            name="Global administrator",
            builtin_key=BuiltinRoleKeys.GLOBAL_ADMIN.value,
        )
        session.add(role)
        accounts = [
            Account(privacy_notice_version=PRIVACY_NOTICE_VERSION, privacy_notice_acknowledged_at=Instant.now())
            for _ in range(recipient_count)
        ]
        session.add_all(accounts)
        await session.flush()
        session.add_all(
            PermissionRoleAssignment(role_id=role.id, subject_account_id=account.id) for account in accounts
        )

    with record_queries(async_session_factory) as statements:
        async with async_session_factory() as session:
            recipients = tuple(
                (
                    await session.scalars(
                        select(Account.id)
                        .where(_is_durable_staff_notification_recipient(Account.id))
                        .order_by(Account.id)
                    )
                ).all()
            )

    assert len(recipients) == recipient_count
    assert len(statements) == 1


async def test_cleanup_removes_expired_inbox_but_keeps_its_source_event(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_delivery(async_session_factory)
    expired_at = Instant.now().subtract(hours=24 * 91)
    async with async_session_factory.begin() as session:
        await session.execute(update(InboxNotification).values(created_at=expired_at))
        await session.execute(update(DomainEvent).values(occurred_at=expired_at))

    assert await transact(repository, lambda uow: uow.notifications.cleanup(retention_days=90), commit=True) == 1

    async with async_session_factory() as session:
        assert await session.scalar(select(InboxNotification)) is None
        assert await session.scalar(select(NotificationDeliveryRecord)) is None
        assert await session.scalar(select(DomainEvent)) is not None


@pytest.mark.parametrize(("recipient_count", "expected_statements"), [(0, 0), (1, 3), (100, 3)])
async def test_candidate_materialization_has_constant_query_count(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
    recipient_count: int,
    expected_statements: int,
) -> None:
    async with async_session_factory.begin() as session:
        accounts = [
            Account(privacy_notice_version=PRIVACY_NOTICE_VERSION, privacy_notice_acknowledged_at=Instant.now())
            for _ in range(recipient_count)
        ]
        session.add_all(accounts)
        await session.flush()
        for index, account in enumerate(accounts, start=1):
            session.add(AccountIdentity(account_id=account.id, provider=IdentityProvider.DISCORD, subject=str(index)))
            session.add(NotificationProfile(account_id=account.id, web_enabled=True, dm_enabled=True))
        event = DomainEvent(event_type="build.confirmed", aggregate_kind="build", aggregate_id=42)
        session.add(event)
        await session.flush()
        materialized_event = DomainEvent(
            id=event.id,
            event_type=event.event_type,
            aggregate_kind=event.aggregate_kind,
            aggregate_id=event.aggregate_id,
            occurred_at=Instant.now(),
        )
        candidates = tuple(
            NotificationCandidate(
                account_id=account.id,
                source_key=f"event:{event.id}:account:{account.id}",
                kind=NotificationKind.BUILD_CONFIRMED,
                payload={"build_id": 42},
            )
            for account in accounts
        )

    with record_queries(async_session_factory) as statements:
        async with async_session_factory.begin() as session:
            await transact(
                repository,
                lambda uow: uow.notifications._insert_candidates(
                    session, event=materialized_event, candidates=candidates
                ),
            )

    assert len(statements) == expected_statements


async def test_candidate_materialization_is_unique_under_concurrent_replay(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with async_session_factory.begin() as session:
        account = Account(privacy_notice_version=PRIVACY_NOTICE_VERSION, privacy_notice_acknowledged_at=Instant.now())
        session.add(account)
        await session.flush()
        session.add(AccountIdentity(account_id=account.id, provider=IdentityProvider.DISCORD, subject="123"))
        session.add(NotificationProfile(account_id=account.id, web_enabled=True, dm_enabled=True))
        event = DomainEvent(event_type="build.confirmed", aggregate_kind="build", aggregate_id=42)
        session.add(event)
        await session.flush()
        materialized_event = DomainEvent(
            id=event.id,
            event_type=event.event_type,
            aggregate_kind=event.aggregate_kind,
            aggregate_id=event.aggregate_id,
            occurred_at=Instant.now(),
        )
        candidate = NotificationCandidate(
            account_id=account.id,
            source_key=f"event:{event.id}:account:{account.id}",
            kind=NotificationKind.BUILD_CONFIRMED,
            payload={"build_id": 42},
        )

    async def replay() -> None:
        async with async_session_factory.begin() as session:
            await transact(
                repository,
                lambda uow: uow.notifications._insert_candidates(
                    session, event=materialized_event, candidates=(candidate,)
                ),
            )

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(replay)
        tasks.start_soon(replay)

    async with async_session_factory() as session:
        assert len((await session.scalars(select(InboxNotification))).all()) == 1
        assert len((await session.scalars(select(NotificationDeliveryRecord))).all()) == 1


async def test_an_account_without_a_receipt_receives_enabled_notifications(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Seed enabled channels and a pending delivery for an account without current consent."""
    delivery_id = await _seed_delivery(async_session_factory, consented=False)
    (claimed,) = await transact(repository, lambda uow: uow.notifications.claim_deliveries(limit=10), commit=True)
    assert claimed.id == delivery_id


async def test_a_consented_account_can_set_channels_without_a_separate_accept_step(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Preference updates create the missing notification profile for a consented account."""
    async with async_session_factory.begin() as session:
        account = Account(privacy_notice_version=PRIVACY_NOTICE_VERSION, privacy_notice_acknowledged_at=Instant.now())
        session.add(account)
        await session.flush()
        account_id = account.id

    preferences = await transact(
        repository,
        lambda uow: uow.notifications.update_preferences(account_id, web_enabled=True, dm_enabled=False),
        commit=True,
    )

    assert preferences is not None
    assert preferences.web_enabled is True
    assert preferences.dm_enabled is False


async def test_staff_fan_out_inserts_one_row_per_eligible_recipient(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Candidate insertion applies consent and channel preferences for each recipient."""
    async with async_session_factory.begin() as session:
        accounts: dict[str, int] = {}
        for name, consented, web, dm in (
            ("both", True, True, True),
            ("web_only", True, True, False),
            ("unconsented", False, True, True),
            ("opted_out", True, False, False),
        ):
            account = Account(
                privacy_notice_version=PRIVACY_NOTICE_VERSION if consented else None,
                privacy_notice_acknowledged_at=Instant.now() if consented else None,
            )
            session.add(account)
            await session.flush()
            session.add(
                AccountIdentity(account_id=account.id, provider=IdentityProvider.DISCORD, subject=f"discord-{name}")
            )
            session.add(NotificationProfile(account_id=account.id, web_enabled=web, dm_enabled=dm))
            accounts[name] = account.id
        record = DomainEvent(event_type="build.submitted", aggregate_kind="build", aggregate_id=7)
        session.add(record)
        await session.flush()
        event = DomainEvent(
            id=record.id,
            event_type="build.submitted",
            aggregate_kind="build",
            aggregate_id=7,
            occurred_at=Instant.now(),
        )

        await transact(
            repository,
            lambda uow: uow.notifications._insert_candidates(
                session,
                event=event,
                candidates=tuple(
                    NotificationCandidate(
                        account_id=account_id,
                        kind=NotificationKind.STAFF_BUILD_SUBMITTED,
                        source_key=f"event:{event.id}:staff:{account_id}",
                        payload={"build_id": 7},
                    )
                    for account_id in sorted(accounts.values())
                ),
            ),
        )

    async with async_session_factory() as session:
        notified = set((await session.scalars(select(InboxNotification.account_id))).all())
        delivered = set((await session.scalars(select(NotificationDeliveryRecord.account_id))).all())

    assert notified == {accounts["both"], accounts["web_only"], accounts["unconsented"]}
    assert delivered == {accounts["both"], accounts["unconsented"]}


async def test_expired_claim_does_not_consume_a_failure_attempt(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    delivery_id = await _seed_delivery(async_session_factory)
    (first,) = await transact(repository, lambda uow: uow.notifications.claim_deliveries(limit=1), commit=True)
    async with async_session_factory.begin() as session:
        await session.execute(
            update(NotificationDeliveryRecord)
            .where(NotificationDeliveryRecord.id == delivery_id)
            .values(claimed_at=Instant.now().subtract(minutes=6))
        )
    (second,) = await transact(repository, lambda uow: uow.notifications.claim_deliveries(limit=1), commit=True)
    assert second.claim_token != first.claim_token
    assert second.attempts == first.attempts == 0
    assert not await transact(
        repository, lambda uow: uow.notifications.fail_delivery(first, "stale", max_attempts=1), commit=True
    )
    assert await transact(
        repository, lambda uow: uow.notifications.fail_delivery(second, "failed", max_attempts=1), commit=True
    )
    async with async_session_factory() as session:
        row = await session.get(NotificationDeliveryRecord, delivery_id)
        assert row is not None
        assert row.attempts == 1
        assert row.dead_at is not None


async def test_dismiss_hides_only_the_recipients_item_and_preserves_delivery(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    delivery_id = await _seed_delivery(async_session_factory)
    visibility = InboxVisibility(include_staff=False)
    async with async_session_factory() as session:
        row = (await session.scalars(select(InboxNotification))).one()
        owner, item = row.account_id, row.id

    async with repository() as uow:
        inbox = uow.notifications
        await inbox.dismiss(owner + 1, item, visibility=visibility)
        assert await inbox.count_inbox(owner, visibility=visibility, unread_only=True) == 1
        await inbox.dismiss(owner, item, visibility=visibility)
        await inbox.dismiss(owner, item, visibility=visibility)
        assert await inbox.count_inbox(owner, visibility=visibility) == 0
        assert await inbox.count_inbox(owner, visibility=visibility, unread_only=True) == 0
        (delivery,) = await inbox.claim_deliveries(limit=1)
        assert delivery.id == delivery_id
