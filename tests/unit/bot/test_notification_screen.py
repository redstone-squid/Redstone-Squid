"""The notification preference and subscription workspace."""

from dataclasses import dataclass
from typing import cast, override
from uuid import UUID

from whenever import Instant

import squid_ui as ui
from squid.bot.notifications_view import NotificationPanel
from squid.core.actors import Actor, UserActor
from squid.core.notifications import (
    DEFAULT_INBOX_VISIBILITY,
    InboxVisibility,
    NotificationPreferences,
    NotificationService,
    SubscriptionKind,
)
from squid.core.notifications.application import FollowedSubject, Inbox, InboxEntry, NotificationEditorSnapshot
from squid.core.notifications.domain import (
    ALL_INBOX_ITEMS,
    InboxListFilters,
    NotificationKind,
    NotificationMessage,
    NotifiedBuild,
    SubscriptionTarget,
)
from squid.core.notifications.models import NotificationSubscription
from squid.core.pagination import FIRST_PAGE, ChronologicalSort, PageSelector
from squid.core.suggestions.domain import Suggestion
from squid_reactivity import transaction
from squid_ui.ext.discord import ActionEvent
from squid_ui.ext.discord.testing import stage
from squid_ui.testing import RecordingResponder, choose, press
from tests.support.acting import ActorBound
from tests.support.discord import FakeClient
from tests.support.notification_edits import NotificationEditRecorder, NotificationWrites
from tests.support.services import bot_application


class NotificationRecorder(ActorBound, NotificationService, NotificationWrites):
    def __init__(self) -> None:
        self.inbox_ids: tuple[int, ...] = (3,)
        self.subscription_reads = 0
        self.subscribe_calls: list[tuple[int, SubscriptionTarget]] = []
        self.inbox_reads: list[Actor] = []
        self.read_changes: list[tuple[int, int, bool, InboxVisibility]] = []

    @override
    async def editor_snapshot(self) -> NotificationEditorSnapshot:
        return NotificationEditorSnapshot(
            await self.preferences(),
            tuple(FollowedSubject(row) for row in await self.subscriptions()),
        )

    @override
    async def preferences(self) -> NotificationPreferences:
        actor = self.acting_actor()
        return NotificationPreferences(actor.require_account_id())

    @override
    async def subscriptions(self) -> tuple[NotificationSubscription, ...]:
        actor = self.acting_actor()
        assert actor.linked_account_id == 7
        self.subscription_reads += 1
        return ()

    @override
    async def set_preferences(self, account_id: int, *, web_enabled: bool, dm_enabled: bool) -> NotificationPreferences:
        return NotificationPreferences(account_id, web_enabled=web_enabled, dm_enabled=dm_enabled)

    @override
    async def subscribe(self, account_id: int, target: SubscriptionTarget) -> NotificationSubscription:
        self.subscribe_calls.append((account_id, target))
        return NotificationSubscription(
            id=1,
            account_id=account_id,
            kind=target.kind,
            creator_id=target.creator_id,
            record_id=target.record_id,
            record_filter=target.record_filter,
            created_at=Instant.now(),
        )

    @override
    async def inbox(
        self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20, filters: InboxListFilters = ALL_INBOX_ITEMS
    ) -> Inbox:
        actor = self.acting_actor()
        self.inbox_reads.append(actor)
        read = {notification_id: value for _, notification_id, value, _ in self.read_changes}
        items = tuple(
            InboxEntry(
                notification_id,
                1 + len(self.read_changes),
                Instant.from_timestamp(notification_id, unit="second"),
                Instant.now() if read.get(notification_id) else None,
                NotificationMessage(NotificationKind.BUILD_CONFIRMED, NotifiedBuild(9)),
            )
            for notification_id in self.inbox_ids
        )
        page = ChronologicalSort.NEWEST.page(
            items,
            selector=selector,
            page_size=page_size,
            identifier=lambda item: item.id,
            created_at=lambda item: item.created_at,
        )
        return Inbox(page, unread_count=sum(item.read_at is None for item in items))

    @override
    async def mark_read(
        self,
        account_id: int,
        notification_id: int,
        *,
        visibility: InboxVisibility = DEFAULT_INBOX_VISIBILITY,
    ) -> None:
        self.read_changes.append((account_id, notification_id, True, visibility))

    @override
    async def mark_unread(
        self,
        account_id: int,
        notification_id: int,
        *,
        visibility: InboxVisibility = DEFAULT_INBOX_VISIBILITY,
    ) -> None:
        self.read_changes.append((account_id, notification_id, False, visibility))


@dataclass(frozen=True)
class ScreenHarness:
    screen: NotificationPanel
    notifications: NotificationRecorder


def make_screen(
    *,
    visibility: InboxVisibility = DEFAULT_INBOX_VISIBILITY,
) -> ScreenHarness:
    notifications = NotificationRecorder()

    async def actor() -> Actor:
        return UserActor(account_id=7, discord_user_id=42)

    return ScreenHarness(
        NotificationPanel(
            client=FakeClient.serving(
                bot_application(notifications=notifications, edits=NotificationEditRecorder(notifications, visibility))
            ),
            actor=actor,
            account_id=7,
        ),
        notifications,
    )


async def test_following_a_creator_refreshes_the_subscription_browser() -> None:
    harness = make_screen()
    screen = harness.screen
    await screen.on_load()
    creator = UUID("11111111-1111-1111-1111-111111111111")
    responder = RecordingResponder()

    with transaction():
        await screen.subscriptions._creator_picked(
            cast(ActionEvent, ui.ActionEvent(context=None, actor=ui.interactions.Actor(id="42"), responder=responder)),
            Suggestion(str(creator), "Builder"),
        )

    assert harness.notifications.subscribe_calls == [
        (7, SubscriptionTarget(SubscriptionKind.CREATOR, creator_id=creator))
    ]
    assert harness.notifications.subscription_reads == 2
    assert len(responder.notices) == 1


async def test_inbox_items_can_be_marked_read_and_unread_without_typing_ids() -> None:
    visibility = InboxVisibility(include_staff=True)
    harness = make_screen(visibility=visibility)
    screen = harness.screen
    await screen.on_load()

    await choose(screen.inbox, "inbox", "3")
    with transaction():
        await press(screen.inbox, "mark_selected_read")
    await choose(screen.inbox, "inbox", "3")
    with transaction():
        await press(screen.inbox, "mark_selected_unread")

    assert harness.notifications.inbox_reads == [UserActor(account_id=7, discord_user_id=42)] * 3
    assert harness.notifications.read_changes == [(7, 3, True, visibility), (7, 3, False, visibility)]


async def test_mounted_inbox_updates_summary_without_undo() -> None:
    harness = make_screen()
    async with stage(harness.screen) as staged:
        tab_key = staged.control("notification-tabs.inbox").key
        (inbox_menu,) = (
            key for key in staged.root.snapshot().handler_keys if key.endswith(".inbox") and key != tab_key
        )
        await staged.select(inbox_menu, ["3"])
        await staged.press("mark_selected_read")
        assert harness.screen.inbox.unread_count == 0
        assert harness.screen.inbox.selected_inbox_ids == ("3",)
        assert harness.screen.subscriptions.selected_ids == ()

        handler_keys = staged.root.snapshot().handler_keys
        assert not any(key.endswith(("edit-undo", "edit-redo")) for key in handler_keys)
        assert not any(key.endswith(".follow-creator") for key in handler_keys)
        assert not any(key.endswith(".web") for key in handler_keys)
        await staged.press("notification-tabs.following")
        assert staged.is_visible("follow-creator")
        await staged.press("notification-tabs.delivery")
        assert staged.is_visible("web")
        await staged.press("notification-tabs.inbox")
        assert harness.screen.inbox.selected_inbox_ids == ("3",)
