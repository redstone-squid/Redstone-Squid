"""Notification aggregates reject stale writers without coupling unrelated inbox items."""

from functools import partial

import anyio
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import PrivacyNoticeReceipt
from squid.core.actors import UserActor
from squid.core.edits.domain import EditCommand, EditResult, EditTarget, EditValues, Revision, RevisionConflictError
from squid.core.events.models import DomainEvent
from squid.core.notifications.application import NotificationService
from squid.core.notifications.domain import (
    NotificationKind,
    NotificationSource,
    RecordSubscriptionFilter,
    SubscriptionKind,
    SubscriptionTarget,
)
from squid.core.notifications.edits import (
    INBOX_EDIT,
    PREFERENCES_EDIT,
    SUBSCRIPTIONS_EDIT,
    InboxReadEdit,
    NotificationPreferencesEdit,
    NotificationSubscriptionsEdit,
    SubscriptionsValues,
)
from squid.core.notifications.errors import NotificationNotFoundError
from squid.core.notifications.models import InboxNotification, NotificationSubscription
from squid.core.permissions.application.services import PermissionService
from tests.support.database import TEST_WORKER, edit_executor


async def test_preferences_and_follows_compete_on_one_account_revision(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    permissions = PermissionService(uow_factory=factory)
    executor = edit_executor(
        factory,
        {
            PREFERENCES_EDIT: NotificationPreferencesEdit(permissions),
            SUBSCRIPTIONS_EDIT: NotificationSubscriptionsEdit(permissions),
        },
    )
    service = partial(NotificationService, uow_factory=factory, permissions=PermissionService(uow_factory=factory))
    async with factory() as uow:
        account = await uow.accounts.create(consent=PrivacyNoticeReceipt.grant_current())
        await uow.commit()
    actor = UserActor(account_id=account.id)
    expected = (Revision(EditTarget.notification_settings(account.id), 0),)
    results: list[EditResult | RevisionConflictError] = []

    async def edit(kind: str, values: EditValues) -> None:
        try:
            results.append(await executor(actor=actor).execute(EditCommand(kind, expected, values)))
        except RevisionConflictError as error:
            results.append(error)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(edit, PREFERENCES_EDIT, EditValues.of({"web_enabled": True}))
        tasks.start_soon(
            edit,
            SUBSCRIPTIONS_EDIT,
            EditValues.of({"create": {"kind": "record_filter", "record_filter": {"build_kinds": ["door"]}}}),
        )
    assert sum(isinstance(result, RevisionConflictError) for result in results) == 1
    saved = next(result for result in results if isinstance(result, EditResult))
    assert saved.receipt is not None
    assert (await service(actor=actor).preferences()).revision == 1
    undone = await executor(actor=actor).execute(saved.receipt.undo(saved.outcome.revisions))
    assert undone.receipt is not None
    assert undone.outcome.revisions[0].value == 2
    await executor(actor=actor).execute(
        EditCommand(
            SUBSCRIPTIONS_EDIT,
            undone.outcome.revisions,
            EditValues.of({"create": {"kind": "record_filter", "record_filter": {"build_kinds": ["utility"]}}}),
        )
    )
    with pytest.raises(RevisionConflictError):
        await executor(actor=actor).execute(saved.receipt.redo(undone.outcome.revisions))


async def test_follow_creation_undo_and_redo_keep_identity_and_monotonic_revision(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    executor = edit_executor(
        factory,
        {SUBSCRIPTIONS_EDIT: NotificationSubscriptionsEdit(PermissionService(uow_factory=factory))},
    )
    async with factory() as uow:
        account = await uow.accounts.create(consent=PrivacyNoticeReceipt.grant_current())
        await uow.commit()
    actor = UserActor(account_id=account.id)
    created = await executor(actor=actor).execute(
        EditCommand(
            SUBSCRIPTIONS_EDIT,
            (Revision(EditTarget.notification_settings(account.id), 0),),
            EditValues.of({"create": {"kind": "record_filter", "record_filter": {"build_kinds": ["door"]}}}),
        )
    )
    assert created.receipt is not None
    subscription = SubscriptionsValues.model_validate(created.receipt.after.unpack()).subscriptions[0]
    undone = await executor(actor=actor).execute(created.receipt.undo(created.outcome.revisions))
    assert undone.receipt is not None
    async with migrated_session_factory() as session:
        row = await session.get(NotificationSubscription, subscription.id)
        assert row is not None
        assert row.enabled is False
    redone = await executor(actor=actor).execute(created.receipt.redo(undone.outcome.revisions))
    assert redone.receipt is not None
    assert redone.receipt.after == created.receipt.after
    assert redone.outcome.revisions[0].value == 3
    repeated = await executor(actor=actor).execute(
        EditCommand(SUBSCRIPTIONS_EDIT, redone.outcome.revisions, created.receipt.command.values)
    )
    assert not repeated.outcome.changed
    assert repeated.outcome.revisions == redone.outcome.revisions
    async with migrated_session_factory() as session:
        assert len((await session.scalars(select(NotificationSubscription))).all()) == 1

    await executor(actor=actor).execute(redone.receipt.undo(redone.outcome.revisions))
    follow, revision = await NotificationService(
        uow_factory=factory, permissions=PermissionService(uow_factory=factory), actor=actor
    ).subscription_snapshot(
        SubscriptionTarget(
            SubscriptionKind.RECORD_FILTER, record_filter=RecordSubscriptionFilter(build_kinds=frozenset({"door"}))
        )
    )
    assert follow is not None
    assert follow.subscription.id == subscription.id
    assert not follow.subscription.enabled
    assert follow.filter_summary is not None
    assert follow.filter_summary.resolve() == "Doors"
    assert revision == 4


async def test_inbox_batch_conflict_is_atomic_and_arrivals_do_not_block_undo(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    executor = edit_executor(factory, {INBOX_EDIT: InboxReadEdit(PermissionService(uow_factory=factory))})
    service = NotificationService(
        uow_factory=factory, permissions=PermissionService(uow_factory=factory), actor=TEST_WORKER.effective
    )
    async with factory() as uow:
        account = await uow.accounts.create(consent=PrivacyNoticeReceipt.grant_current())
        await uow.notifications.update_preferences(account.id, web_enabled=True, dm_enabled=False)
        await uow.commit()
    actor = UserActor(account_id=account.id)

    async def arrive(kind: NotificationKind = NotificationKind.BUILD_CONFIRMED) -> InboxNotification:
        async with migrated_session_factory.begin() as session:
            event = DomainEvent(event_type="build.confirmed", aggregate_kind="build", aggregate_id=1, payload={})
            session.add(event)
            await session.flush()
            row = InboxNotification(
                account_id=account.id,
                event_id=event.id,
                source_key=NotificationSource(event.id, kind).key_for(account.id),
                kind=kind,
                payload={},
                web_visible=True,
            )
            session.add(row)
            await session.flush()
            return row

    first, second = await arrive(), await arrive()
    await executor(actor=UserActor(account_id=account.id)).execute(
        EditCommand(
            INBOX_EDIT,
            (Revision(EditTarget.inbox(second.id), second.revision),),
            EditValues.of({"states": {str(second.id): True}}),
        )
    )
    with pytest.raises(RevisionConflictError):
        await executor(actor=actor).execute(
            EditCommand(
                INBOX_EDIT,
                (Revision(EditTarget.inbox(first.id), 1), Revision(EditTarget.inbox(second.id), 1)),
                EditValues.of({"states": {str(first.id): True, str(second.id): True}}),
            )
        )
    async with migrated_session_factory() as session:
        current = await session.get(InboxNotification, first.id)
        assert current is not None
        assert current.read_at is None
    saved = await executor(actor=actor).execute(
        EditCommand(
            INBOX_EDIT, (Revision(EditTarget.inbox(first.id), 1),), EditValues.of({"states": {str(first.id): True}})
        )
    )
    assert saved.receipt is not None
    repeated = await executor(actor=actor).execute(
        EditCommand(INBOX_EDIT, saved.outcome.revisions, saved.receipt.command.values)
    )
    assert not repeated.outcome.changed
    assert repeated.outcome.revisions == saved.outcome.revisions
    await arrive()
    undone = await executor(actor=actor).execute(saved.receipt.undo(saved.outcome.revisions))
    assert undone.outcome.revisions == (Revision(EditTarget.inbox(first.id), 3),)

    staff = await arrive(NotificationKind.STAFF_BUILD_SUBMITTED)
    staff_saved = await executor(actor=UserActor(account_id=account.id, is_bot_owner=True)).execute(
        EditCommand(
            INBOX_EDIT, (Revision(EditTarget.inbox(staff.id), 1),), EditValues.of({"states": {str(staff.id): True}})
        )
    )
    assert staff_saved.receipt is not None
    with pytest.raises(NotificationNotFoundError):
        await executor(actor=actor).execute(staff_saved.receipt.undo(staff_saved.outcome.revisions))

    repeated = await executor(actor=actor).execute(
        EditCommand(INBOX_EDIT, undone.outcome.revisions, EditValues.of({"states": {str(first.id): False}}))
    )
    assert not repeated.outcome.changed
    assert repeated.outcome.revisions == undone.outcome.revisions
