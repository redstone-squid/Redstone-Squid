"""Notification REST orchestration contracts."""

from collections.abc import Iterator
from types import SimpleNamespace
from typing import cast, override
from uuid import uuid4

import pytest
from whenever import Instant

from squid.api.security import UNBOUNDED, Caller
from squid.api.v1.notifications import (
    create_subscription,
    list_inbox,
    mark_all_read,
    mark_read,
    mark_unread,
)
from squid.api.v1.schemas.notifications import NotificationSubscriptionCreate
from squid.core.actors import Actor, current_acting_context
from squid.core.notifications import (
    DEFAULT_INBOX_VISIBILITY,
    InboxVisibility,
    NotificationPreferences,
    NotificationService,
    RecordSubscriptionFilter,
    SubscriptionKind,
    TagPredicate,
)
from squid.core.notifications.application import (
    FollowedSubject,
    Inbox,
    NotificationEditorSnapshot,
)
from squid.core.notifications.domain import (
    ALL_INBOX_ITEMS,
    InboxListFilters,
    SubscriptionTarget,
)
from squid.core.notifications.models import NotificationSubscription
from squid.core.pagination import FIRST_PAGE, ChronologicalSort, Page, PageSelector
from squid.runtime import ApiApplication
from tests.support.acting import ActorBound
from tests.support.notification_edits import NotificationEditRecorder, NotificationWrites

ACCOUNT = Caller(kind="account", subject="account:7", nodes=UNBOUNDED, account_id=7)


@pytest.fixture(autouse=True)
def _signed_in() -> Iterator[None]:
    """Bind the caller that authentication would, since tests call the handlers directly."""
    with current_acting_context.set(ACCOUNT.context()):
        yield


class NotificationRecorder(ActorBound, NotificationService, NotificationWrites):
    def __init__(self) -> None:
        self.preferences_result = NotificationPreferences(account_id=7)
        self.subscription_result: NotificationSubscription | None = None
        self.inbox_result = Inbox(Page(items=(), total=0, next=None, prev=None), unread_count=0)
        self.follows: tuple[FollowedSubject, ...] = ()
        self.unread: tuple[int, ...] = ()
        self.preference_updates: list[tuple[int, bool, bool]] = []
        self.subscription_calls: list[tuple[int, SubscriptionTarget]] = []
        self.inbox_reads: list[tuple[Actor, PageSelector, int, bool]] = []
        self.read_changes: list[tuple[int, int, bool, InboxVisibility]] = []

    @override
    async def preferences(self) -> NotificationPreferences:
        return self.preferences_result

    @override
    async def set_preferences(self, account_id: int, *, web_enabled: bool, dm_enabled: bool) -> NotificationPreferences:
        self.preference_updates.append((account_id, web_enabled, dm_enabled))
        return self.preferences_result

    @override
    async def subscribe(self, account_id: int, target: SubscriptionTarget) -> NotificationSubscription:
        self.subscription_calls.append((account_id, target))
        assert self.subscription_result is not None
        return self.subscription_result

    @override
    async def inbox(
        self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20, filters: InboxListFilters = ALL_INBOX_ITEMS
    ) -> Inbox:
        self.inbox_reads.append((self.acting_actor(), selector, page_size, filters.unread_only))
        return self.inbox_result

    @override
    async def unread_ids(self, *, through_id: int | None = None) -> tuple[int, ...]:
        return tuple(item for item in self.unread if through_id is None or item <= through_id)

    @override
    async def editor_snapshot(self) -> NotificationEditorSnapshot:
        return NotificationEditorSnapshot(self.preferences_result, self.follows)

    @override
    async def subscription_snapshot(self, target: SubscriptionTarget) -> tuple[FollowedSubject | None, int]:
        if self.subscription_result is None:
            return None, 0
        record_filter = target.record_filter
        return FollowedSubject(
            self.subscription_result, filter_summary=None if record_filter is None else record_filter.summary({})
        ), 1

    @override
    async def mark_read(
        self, account_id: int, notification_id: int, *, visibility: InboxVisibility = DEFAULT_INBOX_VISIBILITY
    ) -> None:
        self.read_changes.append((account_id, notification_id, True, visibility))

    @override
    async def mark_unread(
        self, account_id: int, notification_id: int, *, visibility: InboxVisibility = DEFAULT_INBOX_VISIBILITY
    ) -> None:
        self.read_changes.append((account_id, notification_id, False, visibility))


async def test_record_filter_subscription_preserves_presence_and_exact_predicates() -> None:
    notifications = NotificationRecorder()
    record_filter = RecordSubscriptionFilter(
        door_sizes=frozenset({"3x3"}), tags=(TagPredicate(4), TagPredicate(7, "exact", "slim"))
    )
    notifications.subscription_result = NotificationSubscription(
        id=9,
        account_id=7,
        kind=SubscriptionKind.RECORD_FILTER,
        record_filter=record_filter,
        created_at=Instant.now(),
    )
    request = NotificationSubscriptionCreate.model_validate(
        {
            "kind": "record_filter",
            "filter": {
                "door_sizes": ["3x3"],
                "tags": [{"tag_id": 4, "operator": "present"}, {"tag_id": 7, "operator": "exact", "value": "slim"}],
            },
        }
    )
    response = (
        await create_subscription.fn(
            request,
            notifications,
            ACCOUNT,
            cast(ApiApplication, SimpleNamespace(edits=NotificationEditRecorder(notifications))),
            uuid4(),
            '"notification-settings-7-r0"',
            _reservation=None,
        )
    ).content
    expected = record_filter.as_dict()
    expected["criteria"] = expected.pop("base_titles")
    assert response.filter == expected
    assert response.filter_summary == "3x3 · Tagged Tag #4 · Tag #7: slim"
    assert notifications.subscription_calls == [
        (7, SubscriptionTarget(SubscriptionKind.RECORD_FILTER, record_filter=record_filter))
    ]


async def test_inbox_uses_the_authenticated_account() -> None:
    notifications = NotificationRecorder()
    await list_inbox.fn(notifications, ACCOUNT)
    assert notifications.inbox_reads == [
        (ACCOUNT.context().effective, PageSelector(sort=ChronologicalSort.NEWEST), 20, False)
    ]


async def test_read_and_unread_routes_share_the_resolved_visibility() -> None:
    notifications = NotificationRecorder()
    visibility = InboxVisibility(include_staff=True)
    recorder = NotificationEditRecorder(notifications, visibility)
    application = cast(ApiApplication, SimpleNamespace(edits=recorder))
    assert (await mark_read.fn(3, application, ACCOUNT, uuid4(), '"inbox-3-r1"', _reservation=None)).status_code == 204
    assert (
        await mark_unread.fn(3, application, ACCOUNT, uuid4(), '"inbox-3-r2"', _reservation=None)
    ).status_code == 204
    assert [command.expected[0].value for command in recorder.commands] == [1, 2]
    assert notifications.read_changes == [(7, 3, True, visibility), (7, 3, False, visibility)]


async def test_read_all_marks_unread_items_up_to_the_anchor_at_their_latest_revision() -> None:
    notifications = NotificationRecorder()
    notifications.unread = (3, 5, 8)
    recorder = NotificationEditRecorder(notifications)
    application = cast(ApiApplication, SimpleNamespace(edits=recorder))

    response = await mark_all_read.fn(notifications, application, ACCOUNT, uuid4(), through_id=5, _reservation=None)

    assert response.status_code == 204
    (command,) = recorder.commands
    assert [(version.target.key, version.value) for version in command.expected] == [("3", None), ("5", None)]
    assert [(item, read) for _, item, read, _ in notifications.read_changes] == [(3, True), (5, True)]
