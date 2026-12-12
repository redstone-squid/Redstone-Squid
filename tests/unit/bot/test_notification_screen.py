"""The notification preference and subscription workspace."""

from dataclasses import dataclass, replace
from typing import cast, override
from uuid import UUID

import pytest
from whenever import Instant

import squid_ui as sl
import squid_ui.ext.discord as sd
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
    NotifiedRecord,
    SubscriptionTarget,
)
from squid.core.notifications.models import NotificationSubscription
from squid.core.pagination import FIRST_PAGE, ChronologicalSort, PageSelector
from squid.core.suggestions.domain import Suggestion
from squid.core.tags.domain import TagValueType
from squid_reactivity import transaction
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import stage
from squid_ui.selectors import query, select
from squid_ui.testing import RecordingResponder, choose, labels, press, render_index, render_tree, submit
from tests.support.acting import ActorBound
from tests.support.catalogue import catalogue_name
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


async def test_screen_offers_all_follow_workflows() -> None:
    screen = make_screen().screen
    await screen.on_load()

    await press(screen.tabs, "notification-tabs.following")
    rendered = render_tree(screen)

    assert {"Follow creator", "Follow record", "Follow matching records"} <= set(labels(rendered))


async def test_following_a_creator_refreshes_the_subscription_browser() -> None:
    harness = make_screen()
    screen = harness.screen
    await screen.on_load()
    creator = UUID("11111111-1111-1111-1111-111111111111")
    responder = RecordingResponder()

    with transaction():
        await screen.subscriptions._creator_picked(
            cast(
                sd.ActionEvent, sl.ActionEvent(context=None, actor=sl.interactions.Actor(id="42"), responder=responder)
            ),
            Suggestion(str(creator), "Builder"),
        )

    assert harness.notifications.subscribe_calls == [
        (7, SubscriptionTarget(SubscriptionKind.CREATOR, creator_id=creator))
    ]
    assert harness.notifications.subscription_reads == 2
    assert len(responder.notices) == 1


async def test_following_a_record_filter_uses_typed_tag_input() -> None:
    harness = make_screen()
    screen = harness.screen
    await screen.on_load()
    responder = RecordingResponder()
    screen.subscriptions.filter_tag = Suggestion("4", "Compact")

    with transaction():
        await submit(
            screen.subscriptions,
            "follow-filter",
            {
                "build_kind": "door",
                "criterion": "fastest",
                "opening": "wide",
                "version_scope": "up_to_date",
                "tag_value": "compact",
            },
            responder=responder,
        )

    _, call = harness.notifications.subscribe_calls[-1]
    assert call.kind is SubscriptionKind.RECORD_FILTER
    assert call.record_filter is not None
    record_filter = call.record_filter
    assert record_filter.build_kinds == frozenset({"door"})
    assert record_filter.criteria == {"fastest"}
    assert record_filter.opening.expression == "wide"
    assert record_filter.version_scopes == frozenset({"up_to_date"})
    assert record_filter.tags[0].tag_id == 4
    assert record_filter.tags[0].value == "compact"


async def test_empty_record_filter_does_not_call_the_service() -> None:
    harness = make_screen()
    screen = harness.screen
    await screen.on_load()
    responder = RecordingResponder()

    with transaction():
        await submit(
            screen.subscriptions,
            "follow-filter",
            {
                "build_kind": None,
                "criterion": None,
                "version_scope": None,
                "tag_value": None,
            },
            responder=responder,
        )

    assert harness.notifications.subscribe_calls == []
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
    async with stage(harness.screen) as ui:
        tab_key = ui.control("notification-tabs.inbox").key
        (inbox_menu,) = (key for key in ui.root.snapshot().handler_keys if key.endswith(".inbox") and key != tab_key)
        await ui.select(inbox_menu, ["3"])
        await ui.press("mark_selected_read")
        assert harness.screen.inbox.unread_count == 0
        assert harness.screen.inbox.selected_inbox_ids == ("3",)
        assert harness.screen.subscriptions.selected_ids == ()

        handler_keys = ui.root.snapshot().handler_keys
        assert not any(key.endswith(("edit-undo", "edit-redo")) for key in handler_keys)
        assert not any(key.endswith(".follow-creator") for key in handler_keys)
        assert not any(key.endswith(".web") for key in handler_keys)
        await ui.press("notification-tabs.following")
        assert any(key.endswith(".follow-creator") for key in ui.root.snapshot().handler_keys)
        await ui.press("notification-tabs.delivery")
        assert any(key.endswith(".web") for key in ui.root.snapshot().handler_keys)
        await ui.press("notification-tabs.inbox")
        assert harness.screen.inbox.selected_inbox_ids == ("3",)


async def test_older_inbox_item_can_be_read_and_marked_before_returning_to_the_newest() -> None:
    harness = make_screen()
    harness.notifications.inbox_ids = tuple(range(1, 27))
    async with stage(harness.screen) as ui:
        tab = ui.control("notification-tabs.inbox").key
        (menu,) = (key for key in ui.root.snapshot().handler_keys if key.endswith(".inbox") and key != tab)
        assert ui.control("newer").payload["disabled"]
        await ui.select(menu, ["26"])
        await ui.press("older")
        assert ui.control("older").payload["disabled"]
        assert not harness.screen.inbox.selected_inbox_ids
        await ui.select(menu, ["1"])
        await ui.press("mark_selected_read")
        assert harness.screen.inbox.selected_inbox_ids == ("1",)
        assert harness.screen.inbox.page.items[0].read_at is not None
        assert harness.screen.inbox.unread_count == 25
        await ui.press("newer")
        assert ui.control("newer").payload["disabled"]
        assert len(ui.control(menu).payload["options"]) == 25
        assert not harness.screen.inbox.selected_inbox_ids


async def test_selection_actions_need_something_to_select() -> None:
    # The recorder follows nothing but has inbox entries: unfollowing is impossible, while marking
    # read is greyed out until an entry is selected.
    screen = make_screen().screen
    await screen.on_load()

    tree = render_index(screen)

    assert not query(tree, select(object).key("unfollow_selected")).exists()
    mark_read = query(tree, select(sl.semantic.Action).key("mark_selected_read")).one().node
    assert mark_read.available is False


async def test_follows_after_the_first_page_can_be_selected_and_named() -> None:
    screen = make_screen().screen
    await screen.on_load()
    screen.settings.follows = tuple(
        FollowedSubject(
            NotificationSubscription(
                id=index,
                account_id=7,
                kind=SubscriptionKind.CREATOR,
                creator_id=UUID(int=index),
                created_at=Instant.now(),
            ),
            "Last builder" if index == 31 else None,
        )
        for index in range(1, 32)
    )
    async with stage(screen.subscriptions) as ui:
        await ui.select("unfollow-0", ["1"])
        await ui.press(selector='Button[label="Next"]')
        shown = ui.control("unfollow-25").payload["options"]
        assert [option["value"] for option in shown] == [str(index) for index in range(26, 32)]
        assert any(option["label"] == "Last builder" for option in shown)
        await ui.select("unfollow-25", ["31"])
        assert screen.subscriptions.selected_ids == ("1", "31")
        await ui.press(selector='Button[label="Previous"]')
        assert screen.subscriptions.selected_ids == ("1", "31")
        await ui.select("unfollow-0", [])
        assert screen.subscriptions.selected_ids == ("31",)
        screen.settings.follows = screen.settings.follows[:10]
        screen.subscriptions.reconcile_selection()
        await ui.root.refresh()
        assert screen.subscriptions.selected_ids == ()
        assert len(ui.control("unfollow-0").payload["options"]) == 10
        ui.assert_within_limits()


@pytest.mark.parametrize(
    ("value_type", "value"),
    [(TagValueType.BOOLEAN, False), (TagValueType.NUMERIC, 0.0), (TagValueType.TEXT, "compact")],
)
async def test_tag_filter_keeps_false_and_zero_as_exact_values(
    value_type: TagValueType, value: bool | float | str
) -> None:
    harness = make_screen()
    await harness.screen.on_load()
    controls = harness.screen.subscriptions
    controls.filter_tag = Suggestion("4", "Selected tag")
    controls.filter_tag_type = value_type
    with transaction():
        await submit(controls, "follow-filter", {"tag_value": value}, responder=RecordingResponder())
    saved = harness.notifications.subscribe_calls[-1][1].record_filter
    assert saved is not None
    assert saved.tags[0].operator == "exact"
    assert saved.tags[0].value == value
    assert type(saved.tags[0].value) is type(value)


async def test_inbox_selection_shows_build_context_and_routed_action() -> None:
    screen = make_screen().screen
    await screen.on_load()

    assert "Build #9 was approved." in labels(render_tree(screen.inbox))
    assert "Open build" not in labels(render_tree(screen.inbox))
    await choose(screen.inbox, "inbox", "3")

    details = screen.inbox._selected_details()
    result = sl.planning.plan(cast(sl.DocumentLike[ComponentsV2Target], details), target=sd.DISCORD_V2_DPY27)
    (section,) = result.scene.expect_body(scene.ComponentsV2).children
    assert isinstance(section, scene.Section)
    assert isinstance(section.accessory, scene.RoutedButton)
    assert "/builds/9" in section.accessory.route_id
    assert "Open build" in labels(render_tree(screen.inbox))


async def test_inbox_hides_action_for_notification_without_a_build() -> None:
    screen = make_screen().screen
    await screen.on_load()
    retired = NotificationMessage(
        NotificationKind.RECORD_RETIRED, records=(NotifiedRecord(1, catalogue_name("Fastest")),)
    )
    screen.inbox.page = replace(screen.inbox.page, items=(replace(screen.inbox.page.items[0], message=retired),))
    await choose(screen.inbox, "inbox", "3")

    assert "Open build" not in labels(render_tree(screen.inbox))
    assert "A record you follow no longer has any eligible builds." in labels(render_tree(screen.inbox))


async def test_following_does_not_render_empty_subtext_markers() -> None:
    harness = make_screen()
    async with stage(harness.screen) as ui:
        await ui.press("notification-tabs.following")
        assert not any(line.strip() == "-#" for text in ui.texts() for line in text.splitlines())
        assert any(key.endswith(".filter-tag") for key in ui.root.snapshot().handler_keys)
        assert any(key.endswith(".follow-creator") for key in ui.root.snapshot().handler_keys)
