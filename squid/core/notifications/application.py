"""Notification preference, subscription, and inbox orchestration."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from whenever import Instant

from squid.core.actors import Actor
from squid.core.builds.application.queries import ListedBuild
from squid.core.errors import InvalidStateError
from squid.core.events import DomainEvent
from squid.core.i18n import tr
from squid.core.notifications.domain import (
    ALL_INBOX_ITEMS,
    InboxListFilters,
    InboxVisibility,
    NotificationMessage,
    NotificationPreferences,
    NotifiedBuild,
    PendingNotificationDelivery,
    SubscriptionKind,
    SubscriptionTarget,
)
from squid.core.notifications.models import InboxNotification, NotificationSubscription
from squid.core.pagination import FIRST_PAGE, ChronologicalSort, Page, PageSelector
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import ACCOUNT_SELF_READ, BUILD_SUBMISSION_VIEW_PENDING
from squid.core.settings.domain.runtime import RuntimeSettings
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory
from squid.core.versions.domain import Edition
from squid_i18n import Text


@dataclass(frozen=True, slots=True)
class FollowedSubject:
    """A subscription with the names a reader needs to recognize it.

    `label` is the creator's alias or the record's latest title. It is None for
    filters, which have `filter_summary` instead, and for subjects that no longer exist.
    """

    subscription: NotificationSubscription
    label: str | None = None
    filter_summary: Text | None = None
    edition: Edition | None = None
    """The followed record's edition."""

    @property
    def href(self) -> str | None:
        """The site path of the followed creator or record."""
        match self.subscription.kind:
            case SubscriptionKind.CREATOR if self.label is not None:
                return f"/creators/{self.subscription.creator_id}"
            case SubscriptionKind.RECORD:
                path = f"/records/{(self.edition or 'Java').lower()}/{self.subscription.record_id}"
                scope = self.subscription.record_scope
                return path if scope in {None, "all_time"} else f"{path}?version={scope}"
            case _:
                return None


@dataclass(frozen=True, slots=True)
class SubscriptionListFilters:
    kinds: tuple[SubscriptionKind, ...]
    creator_ids: tuple[UUID, ...] = ()
    record_ids: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class NotificationEditorSnapshot:
    preferences: NotificationPreferences
    follows: tuple[FollowedSubject, ...]

    def subscriptions(
        self, filters: SubscriptionListFilters, *, selector: PageSelector, page_size: int, sort: ChronologicalSort
    ) -> Page[FollowedSubject]:
        follows = [
            follow
            for follow in self.follows
            if (not filters.kinds or follow.subscription.kind in filters.kinds)
            and (not filters.creator_ids or follow.subscription.creator_id in filters.creator_ids)
            and (not filters.record_ids or follow.subscription.record_id in filters.record_ids)
        ]
        return sort.page(
            follows,
            selector=selector,
            page_size=page_size,
            identifier=lambda follow: follow.subscription.id,
            created_at=lambda follow: follow.subscription.created_at,
        )


@dataclass(frozen=True, slots=True)
class InboxEntry:
    """One web-visible notification, naming its build by the build's current title."""

    id: int
    revision: int
    created_at: Instant
    read_at: Instant | None
    message: NotificationMessage


@dataclass(frozen=True, slots=True)
class Inbox:
    """One inbox page and the number of unread items in the whole inbox."""

    page: Page[InboxEntry]
    unread_count: int


class NotificationBuildReader(Protocol):
    async def get_summaries(self, build_ids: Sequence[int]) -> Sequence[ListedBuild]: ...


class NotificationRepository(Protocol):
    """Persistence needed by the notification application service."""

    async def lock_settings(self, account_id: int) -> int: ...

    async def matching_subscription(
        self,
        account_id: int,
        target: SubscriptionTarget,
    ) -> NotificationSubscription | None: ...

    async def get_preferences(self, account_id: int) -> NotificationPreferences: ...

    async def list_subscriptions(self, account_id: int) -> Sequence[NotificationSubscription]: ...

    async def subscription_labels(
        self, subscription_ids: Sequence[int]
    ) -> Mapping[int, tuple[str, Edition | None]]: ...

    async def tag_names(self, tag_ids: set[int]) -> Mapping[int, str]: ...

    async def list_inbox(
        self,
        account_id: int,
        *,
        selector: PageSelector,
        page_size: int,
        visibility: InboxVisibility,
        filters: InboxListFilters = ALL_INBOX_ITEMS,
    ) -> Page[InboxNotification]: ...

    async def count_inbox(self, account_id: int, *, visibility: InboxVisibility, unread_only: bool = False) -> int: ...

    async def dismiss(self, account_id: int, notification_id: int, *, visibility: InboxVisibility) -> None: ...

    async def unread_ids(
        self, account_id: int, *, visibility: InboxVisibility, through_id: int | None
    ) -> Sequence[int]: ...

    async def materialize(self, event: DomainEvent) -> None: ...

    async def cleanup(self, *, retention_days: int) -> int: ...

    async def record_dm_locale(self, discord_id: int, locale: str) -> None: ...

    async def claim_deliveries(self, *, limit: int) -> Sequence[PendingNotificationDelivery]: ...

    async def complete_delivery(self, delivery: PendingNotificationDelivery) -> bool: ...

    async def fail_delivery(self, delivery: PendingNotificationDelivery, error: str, *, max_attempts: int) -> bool: ...

    async def suspend_dm(self, delivery: PendingNotificationDelivery, error: str) -> bool: ...


class NotificationService:
    """Manage notification preferences, subscriptions, inbox access, and DM attempts.

    `materialize` turns a domain event into stored notifications for eligible
    recipients and queues their DMs. Repeated events reuse the same source keys.
    The bot claims queued deliveries, sends them through Discord, and reports
    success or failure here. Every write commits before returning, so the bot
    holds no database transaction open while sending a message.

    Inbox reads derive the account and staff visibility from the effective actor.
    """

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory[NotificationUnitOfWork],
        permissions: PermissionService,
        retention_days: int = 90,
        runtime_settings: Callable[[], Awaitable[RuntimeSettings]] | None = None,
        actor: Actor,
    ) -> None:
        self._actor = actor
        if retention_days < 1:
            msg = tr(t"notifications-retention-days-positive = retention_days must be positive")
            raise InvalidStateError(msg)
        self._uow_factory = uow_factory
        self._permissions = permissions
        self._retention_days = retention_days
        self._runtime_settings = runtime_settings

    async def _reader_account(self) -> int:
        account_id = self._actor.require_account_id()
        await self._permissions.require(self._actor, ACCOUNT_SELF_READ)
        return account_id

    async def _inbox_visibility(self) -> InboxVisibility:
        return InboxVisibility(
            include_staff=(await self._permissions.check(self._actor, BUILD_SUBMISSION_VIEW_PENDING)).allowed
        )

    @staticmethod
    async def _describe(
        uow: NotificationUnitOfWork, rows: Sequence[NotificationSubscription]
    ) -> tuple[FollowedSubject, ...]:
        labels = await uow.notifications.subscription_labels([row.id for row in rows])
        tag_names = await uow.notifications.tag_names(
            {predicate.tag_id for row in rows if row.record_filter is not None for predicate in row.record_filter.tags}
        )
        return tuple(
            FollowedSubject(
                row,
                label,
                Text(row.search_query)
                if row.search_query
                else None
                if row.record_filter is None
                else row.record_filter.summary(tag_names),
                edition,
            )
            for row in rows
            for label, edition in [labels.get(row.id, (None, None))]
        )

    async def editor_snapshot(self) -> NotificationEditorSnapshot:
        account_id = await self._reader_account()
        async with self._uow_factory() as uow:
            await uow.notifications.lock_settings(account_id)
            return NotificationEditorSnapshot(
                await uow.notifications.get_preferences(account_id),
                await self._describe(uow, await uow.notifications.list_subscriptions(account_id)),
            )

    async def subscription_snapshot(self, target: SubscriptionTarget) -> tuple[FollowedSubject | None, int]:
        """Find a stable follow identity, including one disabled since a lost creation response."""
        account_id = await self._reader_account()
        async with self._uow_factory() as uow:
            revision = await uow.notifications.lock_settings(account_id)
            row = await uow.notifications.matching_subscription(account_id, target)
            return (None if row is None else (await self._describe(uow, (row,)))[0]), revision

    async def preferences(self) -> NotificationPreferences:
        """Return preferences, including an implicit disabled profile when absent."""
        account_id = await self._reader_account()
        async with self._uow_factory() as uow:
            return await uow.notifications.get_preferences(account_id)

    async def subscriptions(self) -> Sequence[NotificationSubscription]:
        """List the caller's enabled subscriptions."""
        account_id = await self._reader_account()
        async with self._uow_factory() as uow:
            return await uow.notifications.list_subscriptions(account_id)

    async def inbox(
        self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20, filters: InboxListFilters = ALL_INBOX_ITEMS
    ) -> Inbox:
        """Return one page of web-visible inbox items in newest-first display order."""
        account_id = await self._reader_account()
        visibility = await self._inbox_visibility()
        async with self._uow_factory() as uow:
            if not 1 <= page_size <= 100:
                msg = tr(t"notifications-page-size = page_size must be between 1 and 100")
                raise InvalidStateError(msg)
            page = await uow.notifications.list_inbox(
                account_id, selector=selector, page_size=page_size, visibility=visibility, filters=filters
            )
            unread = (
                page.total
                if filters.unread_only
                else await uow.notifications.count_inbox(account_id, visibility=visibility, unread_only=True)
            )
            build_ids = sorted({build_id for row in page.items if type(build_id := row.payload.get("build_id")) is int})
            builds = {
                build.id: NotifiedBuild(build.id, build.catalogue_name, build.given_name, build.status)
                for build in (listed.summary for listed in await uow.build_queries.get_summaries(build_ids))
            }
        entries = tuple(
            InboxEntry(
                row.id,
                row.revision,
                row.created_at,
                row.read_at,
                NotificationMessage.from_payload(row.kind, row.payload, builds),
            )
            for row in page.items
        )
        return Inbox(page.with_items(entries), unread)

    async def dismiss(self, notification_id: int) -> None:
        """Hide one item from the actor's inbox, preserving its DM delivery."""
        account_id = await self._reader_account()
        visibility = await self._inbox_visibility()
        async with self._uow_factory() as uow:
            await uow.notifications.dismiss(account_id, notification_id, visibility=visibility)
            await uow.commit()

    async def unread_ids(self, *, through_id: int | None = None) -> Sequence[int]:
        """List visible unread items, leaving out those newer than `through_id`."""
        account_id = await self._reader_account()
        visibility = await self._inbox_visibility()
        async with self._uow_factory() as uow:
            return await uow.notifications.unread_ids(account_id, visibility=visibility, through_id=through_id)

    async def materialize(self, event: DomainEvent) -> None:
        """Create eligible recipients' stored notifications and queue their DMs.

        Existing source keys are reused when the event is delivered again.
        """
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            await uow.notifications.materialize(event)
            await uow.commit()

    async def cleanup(self) -> int:
        """Remove expired inbox items and return their count.

        Source events stay: the event log is history that materialization reads.
        """
        self._actor.require_worker()
        retention_days = (
            (await self._runtime_settings()).notification_retention_days
            if self._runtime_settings is not None
            else self._retention_days
        )
        async with self._uow_factory() as uow:
            result = await uow.notifications.cleanup(retention_days=retention_days)
            await uow.commit()
            return result

    async def record_dm_locale(self, locale: str) -> None:
        """Remember the language of the user's Discord client if they have DMs on."""
        discord_id = self._actor.require_discord_user_id()
        async with self._uow_factory() as uow:
            await uow.notifications.record_dm_locale(discord_id, locale)
            await uow.commit()

    async def claim_deliveries(self, *, limit: int = 20) -> Sequence[PendingNotificationDelivery]:
        """Reserve ready Discord DMs and commit their claim tokens before returning."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            if not 1 <= limit <= 100:
                msg = tr(t"notifications-delivery-claim-limit = delivery claim limit must be between 1 and 100")
                raise InvalidStateError(msg)
            result = await uow.notifications.claim_deliveries(limit=limit)
            await uow.commit()
            return result

    async def complete_delivery(self, delivery: PendingNotificationDelivery) -> bool:
        """Mark a DM sent only while this claim still owns its generation."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            result = await uow.notifications.complete_delivery(delivery)
            await uow.commit()
            return result

    async def fail_delivery(self, delivery: PendingNotificationDelivery, error: Exception) -> bool:
        """Retry a failed send, or stop after eight attempts; return whether it became dead.

        Stale claims do nothing and return False. A timeout may occur after Discord
        accepted the message, so retrying can produce a duplicate.
        """
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            result = await uow.notifications.fail_delivery(delivery, str(error)[:4000], max_attempts=8)
            await uow.commit()
            return result

    async def suspend_dm(self, delivery: PendingNotificationDelivery, error: Exception) -> bool:
        """Disable DMs after Discord rejects a send, returning False if its claim is stale."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            result = await uow.notifications.suspend_dm(delivery, str(error)[:4000])
            await uow.commit()
            return result


__all__ = ["FollowedSubject", "Inbox", "InboxEntry", "NotificationRepository", "NotificationService"]


class NotificationUnitOfWork(UnitOfWork, Protocol):
    @property
    def notifications(self) -> NotificationRepository: ...

    @property
    def build_queries(self) -> NotificationBuildReader: ...
