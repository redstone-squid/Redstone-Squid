"""Shared edits for channel preferences, stable follows, and per-item read state."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, Self, override
from uuid import UUID

from pydantic import BaseModel, ConfigDict, JsonValue, StrictBool
from whenever import Instant

from squid.core.actors import Actor
from squid.core.edits.application import EditUnitOfWork
from squid.core.edits.domain import EditCommand, EditTarget, EditValues, PreparedEdit, Revision, require_revision
from squid.core.edits.fields import Aggregate, FieldCommand
from squid.core.errors import (
    AccountRequiredError,
    DataIntegrityError,
    OwnershipRequiredError,
    ValidationError,
)
from squid.core.notifications.application import NotificationRepository, NotificationUnitOfWork
from squid.core.notifications.domain import (
    InboxVisibility,
    NotificationPreferences,
    RecordSubscriptionFilter,
    SubscriptionKind,
    SubscriptionTarget,
)
from squid.core.notifications.errors import NotificationNotFoundError, NotificationSubscriptionNotFoundError
from squid.core.notifications.models import InboxNotification, NotificationSubscription
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import ACCOUNT_SELF_MANAGE, BUILD_SUBMISSION_VIEW_PENDING

PREFERENCES_EDIT = "notifications.preferences"
SUBSCRIPTIONS_EDIT = "notifications.subscriptions"
INBOX_EDIT = "notifications.read"


def notification_target(account_id: int) -> EditTarget:
    return EditTarget("notification-settings", str(account_id))


def inbox_target(notification_id: int) -> EditTarget:
    return EditTarget("inbox", str(notification_id))


class NotificationEditRepository(NotificationRepository, Protocol):
    async def update_preferences(
        self, account_id: int, *, web_enabled: bool, dm_enabled: bool
    ) -> NotificationPreferences | None: ...

    async def subscription_target_exists(self, target: SubscriptionTarget) -> bool:
        """Whether a followed creator or record exists; always true for a filter."""
        ...

    async def advance_settings(self, account_id: int) -> int: ...

    async def subscription(self, account_id: int, subscription_id: int) -> NotificationSubscription | None: ...

    async def reserve_subscription_id(self) -> int: ...

    async def save_subscription(self, row: NotificationSubscription) -> None: ...

    async def lock_inbox(
        self, account_id: int, ids: tuple[int, ...], *, visibility: InboxVisibility
    ) -> Sequence[InboxNotification]: ...

    async def flush_inbox(self) -> None: ...


class NotificationEditUnitOfWork(NotificationUnitOfWork, EditUnitOfWork, PermissionUnitOfWork, Protocol):
    @property
    @override
    def notifications(self) -> NotificationEditRepository: ...


async def authorize(
    uow: NotificationEditUnitOfWork, permissions: PermissionService, actor: Actor, account_id: int
) -> None:
    if actor.linked_account_id != account_id:
        raise OwnershipRequiredError
    await permissions.require(actor, ACCOUNT_SELF_MANAGE, uow=uow)


class NotificationSettingsEdit:
    def __init__(self, permissions: PermissionService) -> None:
        self._permissions = permissions

    @staticmethod
    def account_id(command: EditCommand) -> int:
        if len(command.expected) != 1 or command.expected[0].target.kind != "notification-settings":
            message = "Notification settings edits must guard the account's notification revision"
            raise ValueError(message)
        return int(command.expected[0].target.key)

    async def lock(self, uow: NotificationEditUnitOfWork, command: EditCommand) -> Revision:
        account_id = self.account_id(command)
        return require_revision(command.expected[0], await uow.notifications.lock_settings(account_id))


class PreferencesValues(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    web_enabled: bool
    dm_enabled: bool


@dataclass(slots=True)
class NotificationSettingsState:
    account_id: int
    revision: int


class NotificationPreferencesEdit(
    FieldCommand[NotificationEditUnitOfWork, NotificationSettingsState, PreferencesValues]
):
    def __init__(self, permissions: PermissionService) -> None:
        async def load(uow: NotificationEditUnitOfWork, command: EditCommand) -> NotificationSettingsState:
            account_id = int(command.expected[0].target.key)
            return NotificationSettingsState(account_id, await uow.notifications.lock_settings(account_id))

        async def flush(
            uow: NotificationEditUnitOfWork, root: NotificationSettingsState, expected: Revision
        ) -> Revision:
            return Revision(expected.target, root.revision)

        async def authorize_root(
            uow: NotificationEditUnitOfWork, actor: Actor, root: NotificationSettingsState
        ) -> None:
            await authorize(uow, permissions, actor, root.account_id)

        super().__init__(
            Aggregate("notification-settings", load, lambda root: root.revision, flush),
            PreferencesValues,
            authorize_root,
        )

    @override
    async def capture(
        self, uow: NotificationEditUnitOfWork, root: NotificationSettingsState, command: EditCommand
    ) -> PreferencesValues:
        return PreferencesValues.model_validate(
            await uow.notifications.get_preferences(root.account_id), from_attributes=True
        )

    @override
    async def write(
        self,
        uow: NotificationEditUnitOfWork,
        root: NotificationSettingsState,
        before: PreferencesValues,
        after: PreferencesValues,
    ) -> None:
        result = await uow.notifications.update_preferences(
            root.account_id, web_enabled=after.web_enabled, dm_enabled=after.dm_enabled
        )
        assert result is not None
        root.revision = result.revision


class SubscriptionTargetValues(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: SubscriptionKind
    creator_id: UUID | None = None
    record_id: int | None = None
    record_filter: dict[str, JsonValue] | None = None
    # Revisions saved before record follows had scopes followed all-time.
    record_scope: str | None = None
    search_query: str | None = None

    @classmethod
    def of(cls, target: SubscriptionTarget) -> Self:
        return cls(
            kind=target.kind,
            creator_id=target.creator_id,
            search_query=target.search_query,
            record_id=target.record_id,
            record_filter=None if target.record_filter is None else target.record_filter.as_dict(),
            record_scope=target.record_scope,
        )

    def to_target(self) -> SubscriptionTarget:
        try:
            record_filter = (
                None if self.record_filter is None else RecordSubscriptionFilter.from_dict(dict(self.record_filter))
            )
        except DataIntegrityError as error:
            raise ValidationError(str(error)) from error
        scope = self.record_scope or ("all_time" if self.record_id is not None else None)
        return SubscriptionTarget(self.kind, self.creator_id, self.record_id, record_filter, scope, self.search_query)


class SubscriptionValues(SubscriptionTargetValues):
    id: int
    enabled: bool

    @classmethod
    def from_row(cls, row: NotificationSubscription) -> SubscriptionValues:
        return cls(
            id=row.id,
            kind=row.kind,
            creator_id=row.creator_id,
            search_query=row.search_query,
            record_id=row.record_id,
            record_filter=None if row.record_filter is None else row.record_filter.as_dict(),
            record_scope=row.record_scope,
            enabled=row.enabled,
        )


class SubscriptionsValues(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subscriptions: tuple[SubscriptionValues, ...]

    def values(self) -> EditValues:
        return EditValues.of(self.model_dump(mode="json"))


class StatesValues(BaseModel):
    model_config = ConfigDict(extra="forbid")
    states: dict[int, StrictBool]


class NotificationSubscriptionsEdit(NotificationSettingsEdit):
    @staticmethod
    async def require_target(repository: NotificationEditRepository, target: SubscriptionTarget) -> None:
        if not await repository.subscription_target_exists(target):
            raise NotificationSubscriptionNotFoundError

    async def prepare(self, uow: NotificationEditUnitOfWork, command: EditCommand) -> PreparedEdit:
        actor = uow.context.effective
        revision = await self.lock(uow, command)
        account_id = self.account_id(command)
        await authorize(uow, self._permissions, actor, account_id)
        values = command.values.unpack()
        before: list[SubscriptionValues] = []
        after: list[SubscriptionValues] = []
        if set(values) == {"create"}:
            target = SubscriptionTargetValues.model_validate(values["create"]).to_target()
            await self.require_target(uow.notifications, target)
            existing = await uow.notifications.matching_subscription(account_id, target)
            if existing is None:
                existing = NotificationSubscription(
                    id=await uow.notifications.reserve_subscription_id(),
                    account_id=account_id,
                    kind=target.kind,
                    creator_id=target.creator_id,
                    search_query=target.search_query,
                    record_id=target.record_id,
                    record_filter=target.record_filter,
                    record_scope=target.record_scope,
                    enabled=False,
                )
            previous = SubscriptionValues.from_row(existing)
            before.append(previous)
            after.append(previous.model_copy(update={"enabled": True}))
        else:
            if set(values) == {"states"}:
                states = StatesValues.model_validate(values).states
                requested_targets = {}
            else:
                requested = SubscriptionsValues.model_validate(values).subscriptions
                states = {item.id: item.enabled for item in requested}
                if len(states) != len(requested):
                    message = "A follow may occur only once in an edit."
                    raise ValidationError(message)
                requested_targets = {item.id: item.to_target() for item in requested}
            active = {row.id: row.target for row in await uow.notifications.list_subscriptions(account_id)}
            for subscription_id, enabled in sorted(states.items()):
                row = await uow.notifications.subscription(account_id, subscription_id)
                if row is None:
                    raise NotificationSubscriptionNotFoundError
                if subscription_id in requested_targets and requested_targets[subscription_id] != row.target:
                    message = "A follow edit can only change whether it is enabled."
                    raise ValidationError(message)
                if enabled:
                    await self.require_target(uow.notifications, row.target)
                    active[row.id] = row.target
                else:
                    active.pop(row.id, None)
                previous = SubscriptionValues.from_row(row)
                before.append(previous)
                after.append(previous.model_copy(update={"enabled": enabled}))

            SubscriptionTarget.require_unique(active.values())
        return PreparedEdit(
            SubscriptionsValues(subscriptions=tuple(before)).values(),
            SubscriptionsValues(subscriptions=tuple(after)).values(),
            revisions=(revision,),
        )

    async def apply(
        self, uow: NotificationEditUnitOfWork, command: EditCommand, prepared: PreparedEdit
    ) -> tuple[Revision, ...]:
        account_id = self.account_id(command)
        for desired in sorted(
            SubscriptionsValues.model_validate(prepared.after.unpack()).subscriptions, key=lambda row: row.enabled
        ):
            row = await uow.notifications.subscription(account_id, desired.id)
            if row is None:
                row = NotificationSubscription(
                    id=desired.id,
                    account_id=account_id,
                    kind=desired.kind,
                    creator_id=desired.creator_id,
                    search_query=desired.search_query,
                    record_id=desired.record_id,
                    record_filter=desired.to_target().record_filter,
                    record_scope=desired.to_target().record_scope,
                    enabled=desired.enabled,
                )
            else:
                row.enabled = desired.enabled
            await uow.notifications.save_subscription(row)
        revision = await uow.notifications.advance_settings(account_id)
        return (Revision(notification_target(account_id), revision),)


class InboxReadEdit:
    def __init__(self, permissions: PermissionService) -> None:
        self._permissions = permissions

    async def rows(
        self, uow: NotificationEditUnitOfWork, actor: Actor, command: EditCommand
    ) -> Sequence[InboxNotification]:
        account_id = actor.linked_account_id
        if account_id is None:
            raise AccountRequiredError
        await uow.notifications.lock_settings(account_id)
        await authorize(uow, self._permissions, actor, account_id)
        values = StatesValues.model_validate(command.values.unpack())
        if {inbox_target(key) for key in values.states} != {version.target for version in command.expected}:
            message = "Read-state edits must guard exactly the selected inbox items."
            raise ValidationError(message)
        visibility = InboxVisibility(
            include_staff=(await self._permissions.check(actor, BUILD_SUBMISSION_VIEW_PENDING, uow=uow)).allowed
        )
        rows = await uow.notifications.lock_inbox(account_id, tuple(sorted(values.states)), visibility=visibility)
        if {row.id for row in rows} != values.states.keys():
            raise NotificationNotFoundError
        versions = {version.target: version for version in command.expected}
        for row in rows:
            require_revision(versions[inbox_target(row.id)], row.revision)
        return rows

    async def prepare(self, uow: NotificationEditUnitOfWork, command: EditCommand) -> PreparedEdit:
        actor = uow.context.effective
        rows = await self.rows(uow, actor, command)
        before = StatesValues(states={row.id: row.read_at is not None for row in rows})
        after = StatesValues.model_validate(command.values.unpack())
        return PreparedEdit(
            EditValues.of(before.model_dump(mode="json")),
            EditValues.of(after.model_dump(mode="json")),
            revisions=tuple(Revision(inbox_target(row.id), row.revision) for row in rows),
        )

    async def apply(
        self, uow: NotificationEditUnitOfWork, command: EditCommand, prepared: PreparedEdit
    ) -> tuple[Revision, ...]:
        rows = await self.rows(uow, uow.context.effective, command)
        states = StatesValues.model_validate(prepared.after.unpack()).states
        for row in rows:
            row.read_at = row.read_at or Instant.now() if states[row.id] else None
        await uow.notifications.flush_inbox()
        return tuple(Revision(inbox_target(row.id), row.revision) for row in rows)
