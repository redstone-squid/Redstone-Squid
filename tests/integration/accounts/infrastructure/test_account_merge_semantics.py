"""Transaction-level account merge semantics across persistence contexts."""

import uuid
from functools import partial

import anyio
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import PRIVACY_NOTICE_VERSION, ClaimStatus, IdentityProvider
from squid.core.accounts.errors import AccountNotFoundError
from squid.core.accounts.models import Account, AccountIdentity, AliasClaim, CreatorAlias
from squid.core.builds.domain import BuildStatus
from squid.core.builds.form import SubmissionOrigin
from squid.core.builds.models import Utility
from squid.core.collections.models import BuildFavourite
from squid.core.errors import DataIntegrityError
from squid.core.events.models import DomainEvent
from squid.core.notifications.domain import (
    NotificationCandidate,
    NotificationKind,
    RecordSubscriptionFilter,
    SubscriptionKind,
)
from squid.core.notifications.models import (
    InboxNotification,
    NotificationDeliveryRecord,
    NotificationProfile,
    NotificationSubscription,
)
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.timeline_models import TimelineTitle
from squid.core.settings.models import RuntimeSettingChange, ServerSetting
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.voting.domain import PollScope, VoteChoice, VoteKind, VoteSessionResult, VoteStatus, VoteVisibility
from squid.core.voting.models import GenericVoteSession, Vote, VoteSession, VoteSessionOption
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.database import TEST_WORKER
from tests.support.record_categories import stored_category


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


@pytest.mark.parametrize(
    "profile_state",
    ["healthy_survivor", "healthy_absorbed", "both_suspended_disabled", "disabled_unsuspended"],
)
async def test_profile_merge_preserves_realistic_dm_health_states(
    migrated_session_factory: async_sessionmaker[AsyncSession],
    profile_state: str,
) -> None:
    accounts = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    survivor = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    absorbed = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    assert survivor.id is not None
    assert absorbed.id is not None
    suspended_at = Instant.now()
    survivor_healthy = profile_state == "healthy_survivor"
    absorbed_healthy = profile_state == "healthy_absorbed"
    both_suspended = profile_state == "both_suspended_disabled"
    async with build_edit_session(migrated_session_factory) as session:
        session.add_all(
            [
                NotificationProfile(
                    account_id=survivor.id,
                    web_enabled=False,
                    dm_enabled=survivor_healthy,
                    dm_suspended_at=suspended_at if both_suspended or absorbed_healthy else None,
                ),
                NotificationProfile(
                    account_id=absorbed.id,
                    web_enabled=False,
                    dm_enabled=absorbed_healthy,
                    dm_suspended_at=suspended_at if both_suspended or survivor_healthy else None,
                ),
            ]
        )

    await transact(
        accounts,
        lambda uow: uow.accounts.merge(surviving_account_id=survivor.id, absorbed_account_id=absorbed.id),
        commit=True,
    )

    async with migrated_session_factory() as session:
        profile = await session.get(NotificationProfile, survivor.id)
    assert profile is not None
    assert profile.dm_enabled is (survivor_healthy or absorbed_healthy)
    assert profile.dm_suspended_at == (suspended_at.round("microsecond", mode="floor") if both_suspended else None)


async def test_profile_merge_inserts_an_absorbed_only_profile_for_the_survivor(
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
        session.add(NotificationProfile(account_id=absorbed.id, web_enabled=True, dm_enabled=False))

    await transact(
        accounts,
        lambda uow: uow.accounts.merge(surviving_account_id=survivor.id, absorbed_account_id=absorbed.id),
        commit=True,
    )

    async with migrated_session_factory() as session:
        profile = await session.get(NotificationProfile, survivor.id)
        absorbed_profile = await session.get(NotificationProfile, absorbed.id)
    assert profile is not None
    assert profile.web_enabled is True
    assert profile.dm_enabled is False
    assert profile.dm_suspended_at is None
    assert absorbed_profile is None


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


async def test_record_key_merge_replay_and_stale_delivery_completion_are_idempotent(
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
        account_rows = tuple(
            (await session.scalars(select(Account).where(Account.id.in_((survivor.id, absorbed.id))))).all()
        )
        for account in account_rows:
            account.privacy_notice_version = PRIVACY_NOTICE_VERSION
            account.privacy_notice_acknowledged_at = Instant.now()
        session.add(
            AccountIdentity(
                account_id=absorbed.id,
                provider=IdentityProvider.DISCORD,
                subject="700000000000000009",
            )
        )
        session.add_all(
            [
                NotificationProfile(account_id=survivor.id, web_enabled=True, dm_enabled=False),
                NotificationProfile(account_id=absorbed.id, web_enabled=True, dm_enabled=True),
            ]
        )
        record = TimelineTitle(
            base_title=RecordCriterion.FASTEST,
            build_kind=BuildKind.DOOR,
            edition="Java",
            category_id=await stored_category(session),
            fingerprint=b"",
        )
        session.add(record)
        await session.flush()
        event = DomainEvent(event_type="record_run.activated", aggregate_kind="record_run", aggregate_id=5)
        survivor_follow, absorbed_follow = [
            NotificationSubscription(
                account_id=account_id, kind=SubscriptionKind.RECORD, record_id=record.id, record_scope="all_time"
            )
            for account_id in (survivor.id, absorbed.id)
        ]
        session.add_all([event, survivor_follow, absorbed_follow])
        await session.flush()
        notification = InboxNotification(
            account_id=absorbed.id,
            event_id=event.id,
            source_key=f"event:{event.id}:record-build:42:account:{absorbed.id}",
            kind=NotificationKind.RECORD_GAINED,
            payload={"build_id": 42, "records": []},
            web_visible=True,
        )
        session.add(notification)
        session.add(
            InboxNotification(
                account_id=survivor.id,
                event_id=event.id,
                source_key=f"event:{event.id}:record-build:42:account:{survivor.id}",
                kind=NotificationKind.RECORD_GAINED,
                payload={"build_id": 42, "records": []},
                web_visible=True,
            )
        )
        await session.flush()
        session.add(
            NotificationDeliveryRecord(
                notification_id=notification.id, account_id=absorbed.id, subscription_ids=[absorbed_follow.id]
            )
        )
        event_value = DomainEvent(
            id=event.id,
            event_type=event.event_type,
            aggregate_kind=event.aggregate_kind,
            aggregate_id=event.aggregate_id,
            occurred_at=event.occurred_at,
            payload=event.payload,
            schema_version=event.schema_version,
        )

    notifications = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    (stale_claim,) = await transact(notifications, lambda uow: uow.notifications.claim_deliveries(limit=1), commit=True)
    await transact(
        accounts,
        lambda uow: uow.accounts.merge(surviving_account_id=survivor.id, absorbed_account_id=absorbed.id),
        commit=True,
    )
    assert (
        await transact(notifications, lambda uow: uow.notifications.complete_delivery(stale_claim), commit=True)
        is False
    )
    async with build_edit_session(migrated_session_factory) as session:
        await transact(
            notifications,
            lambda uow: uow.notifications._insert_candidates(
                session,
                event=event_value,
                candidates=(
                    NotificationCandidate(
                        account_id=survivor.id,
                        kind=NotificationKind.RECORD_GAINED,
                        source_key=f"event:{event_value.id}:record-build:42:account:{survivor.id}",
                        payload={"build_id": 42, "records": []},
                    ),
                ),
            ),
        )

    async with migrated_session_factory() as session:
        merged = tuple(
            (await session.scalars(select(InboxNotification).where(InboxNotification.event_id == event.id))).all()
        )
        delivery = (await session.scalars(select(NotificationDeliveryRecord))).one()
    assert len(merged) == 1
    assert merged[0].source_key == f"event:{event.id}:record-build:42:account:{survivor.id}"
    assert delivery.account_id == survivor.id
    assert delivery.generation > stale_claim.generation
    assert delivery.subscription_ids == [survivor_follow.id]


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


async def test_core_conflict_statements_collapse_claim_vote_and_subscription_collisions(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    accounts = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    survivor = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    absorbed = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    assert survivor.id is not None
    assert absorbed.id is not None
    creator_id = uuid.UUID("f0000000-0000-4000-8000-000000000002")
    disabled_creator_id = uuid.UUID("f0000000-0000-4000-8000-000000000003")
    resolved_at = Instant.now()
    record_filter: dict[str, object] = {"build_kinds": ["door"]}
    async with build_edit_session(migrated_session_factory) as session:
        # Ballots record the guild they were cast in, which must have a settings row.
        session.add(ServerSetting(server_id=1))
        alias = CreatorAlias(name="Merge Builder")
        vote_session = VoteSession(
            status=VoteStatus.OPEN,
            result=VoteSessionResult.PENDING,
            author_account_id=survivor.id,
            kind=VoteKind.GENERIC,
            pass_threshold=None,
            fail_threshold=None,
        )
        session.add_all([alias, vote_session])
        await session.flush()
        session.add(
            GenericVoteSession(
                vote_session_id=vote_session.id,
                guild_id=None,
                question="Merge preferences?",
                visibility=VoteVisibility.VISIBLE_LIVE,
                scope=PollScope.GUILD,
                deadline=resolved_at.add(hours=1),
            )
        )
        options = [
            VoteSessionOption(
                vote_session=vote_session,
                vote_session_id=vote_session.id,
                identifier=label,
                choice=VoteChoice.APPROVE,
                position=position,
            )
            for position, label in enumerate(("yes", "no"))
        ]
        session.add_all(options)
        await session.flush()
        session.add_all(
            [
                AliasClaim(alias_id=alias.id, account_id=survivor.id),
                AliasClaim(alias_id=alias.id, account_id=absorbed.id),
                AliasClaim(
                    alias_id=alias.id,
                    account_id=survivor.id,
                    status=ClaimStatus.APPROVED,
                    resolved_at=resolved_at,
                ),
                AliasClaim(
                    alias_id=alias.id,
                    account_id=absorbed.id,
                    status=ClaimStatus.REJECTED,
                    resolved_at=resolved_at,
                ),
                Vote(
                    vote_session_id=vote_session.id,
                    account_id=survivor.id,
                    guild_id=1,
                    option_identifier=options[0].identifier,
                    emoji=None,
                    weight=1.0,
                ),
                Vote(
                    vote_session_id=vote_session.id,
                    account_id=absorbed.id,
                    guild_id=1,
                    option_identifier=options[1].identifier,
                    emoji=None,
                    weight=1.0,
                ),
                NotificationSubscription(
                    account_id=survivor.id,
                    kind=SubscriptionKind.CREATOR,
                    creator_id=creator_id,
                ),
                NotificationSubscription(
                    account_id=absorbed.id,
                    kind=SubscriptionKind.CREATOR,
                    creator_id=creator_id,
                ),
                NotificationSubscription(
                    account_id=survivor.id,
                    kind=SubscriptionKind.CREATOR,
                    creator_id=disabled_creator_id,
                    enabled=False,
                ),
                NotificationSubscription(
                    account_id=absorbed.id,
                    kind=SubscriptionKind.CREATOR,
                    creator_id=disabled_creator_id,
                    enabled=False,
                ),
                NotificationSubscription(
                    account_id=survivor.id,
                    kind=SubscriptionKind.RECORD_FILTER,
                    record_filter=RecordSubscriptionFilter.from_dict(record_filter),
                ),
                NotificationSubscription(
                    account_id=absorbed.id,
                    kind=SubscriptionKind.RECORD_FILTER,
                    record_filter=RecordSubscriptionFilter.from_dict(record_filter),
                ),
            ]
        )

    await transact(
        accounts,
        lambda uow: uow.accounts.merge(surviving_account_id=survivor.id, absorbed_account_id=absorbed.id),
        commit=True,
    )

    async with migrated_session_factory() as session:
        claims = tuple(
            (await session.execute(select(AliasClaim.account_id, AliasClaim.status).order_by(AliasClaim.id))).all()
        )
        vote_accounts = tuple(await session.scalars(select(Vote.account_id)))
        subscriptions = tuple(
            (
                await session.execute(
                    select(
                        NotificationSubscription.account_id,
                        NotificationSubscription.kind,
                        NotificationSubscription.creator_id,
                        NotificationSubscription.record_id,
                        NotificationSubscription.record_filter,
                        NotificationSubscription.enabled,
                    ).order_by(NotificationSubscription.id)
                )
            ).all()
        )
    # Pending duplicates collapse, but resolved claims remain as distinct audit history.
    assert claims == (
        (survivor.id, ClaimStatus.PENDING),
        (survivor.id, ClaimStatus.APPROVED),
        (survivor.id, ClaimStatus.REJECTED),
    )
    assert vote_accounts == (survivor.id,)
    assert len(subscriptions) == 3
    assert all(subscription.account_id == survivor.id for subscription in subscriptions)
    assert {(subscription.kind, subscription.enabled) for subscription in subscriptions} == {
        (SubscriptionKind.CREATOR, True),
        (SubscriptionKind.CREATOR, False),
        (SubscriptionKind.RECORD_FILTER, True),
    }
    record_subscription = next(
        subscription for subscription in subscriptions if subscription.kind is SubscriptionKind.RECORD_FILTER
    )
    assert record_subscription.creator_id is None
    assert record_subscription.record_id is None
    assert record_subscription.record_filter == RecordSubscriptionFilter.from_dict(record_filter)


async def test_runtime_settings_audit_follows_the_surviving_account(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    accounts = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    survivor = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    absorbed = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    async with migrated_session_factory() as session:
        session.add(
            RuntimeSettingChange(
                actor_account_id=absorbed.id,
                before={"welcome_enabled": True},
                after={"welcome_enabled": False},
            )
        )
        await session.commit()
    await transact(
        accounts,
        lambda uow: uow.accounts.merge(surviving_account_id=survivor.id, absorbed_account_id=absorbed.id),
        commit=True,
    )
    async with migrated_session_factory() as session:
        audit = (await session.scalars(select(RuntimeSettingChange))).one()
        assert audit.actor_account_id == survivor.id
        assert audit.after == {"welcome_enabled": False}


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
