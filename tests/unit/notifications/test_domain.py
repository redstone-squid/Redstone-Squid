"""Notification filter and delivery rendering contracts."""

from uuid import UUID

import pytest

from squid.bot.notification_text import notification_details
from squid.bot.notifications_cog import render_delivery
from squid.core.notifications import PendingNotificationDelivery, RecordSubscriptionFilter, TagPredicate
from squid.core.notifications.domain import (
    NotificationKind,
    NotificationMessage,
    NotifiedBuild,
    NotifiedRecord,
    SubscriptionKind,
    SubscriptionTarget,
)
from tests.support.catalogue import catalogue_name


def test_record_filter_round_trips_presence_and_exact_tag_predicates() -> None:
    record_filter = RecordSubscriptionFilter(
        build_kinds=frozenset({"door"}),
        criteria=frozenset({"fastest"}),
        tags=(TagPredicate(4), TagPredicate(7, "exact", 3.5)),
    )

    assert RecordSubscriptionFilter.from_dict(record_filter.as_dict()) == record_filter


@pytest.mark.parametrize(
    ("build_kinds", "door_size", "message"),
    [
        (frozenset(), "3by3", "unsupported door size"),
        (frozenset({"door", "extender"}), "3x3", "only be combined with doors"),
    ],
)
def test_record_filter_rejects_unusable_door_sizes(build_kinds: frozenset[str], door_size: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        RecordSubscriptionFilter(build_kinds=build_kinds, door_sizes=frozenset({door_size}))


def test_follow_equivalence_matches_stored_filters() -> None:
    def target(value: bool | int | float, *, reverse: bool = False) -> SubscriptionTarget:
        tags = (TagPredicate(1), TagPredicate(2, "exact", value))
        return SubscriptionTarget(
            SubscriptionKind.RECORD_FILTER, record_filter=RecordSubscriptionFilter(tags=tags[::-1] if reverse else tags)
        )

    SubscriptionTarget.require_unique([target(value=True), target(1)])
    with pytest.raises(ValueError, match="equivalent follow"):
        SubscriptionTarget.require_unique([target(1), target(1.0, reverse=True)])


def test_presence_and_exact_predicates_enforce_distinct_shapes() -> None:
    with pytest.raises(ValueError, match="cannot include"):
        TagPredicate(4, "present", value=True)
    with pytest.raises(ValueError, match="require a value"):
        TagPredicate(4, "exact")


def test_staff_submission_delivery_uses_pending_review_command_not_public_link() -> None:
    delivery = PendingNotificationDelivery(
        id=1,
        generation=1,
        discord_id=2,
        nonce=UUID("11111111-1111-1111-1111-111111111111"),
        claim_token=UUID("22222222-2222-2222-2222-222222222222"),
        attempts=1,
        kind=NotificationKind.STAFF_BUILD_SUBMITTED,
        payload={"build_id": 42},
    )

    rendered = render_delivery(delivery, "https://example.test")

    assert rendered == (
        "Build #42 is awaiting staff review.\nOpen it in Discord with `/build browse id:42`.\n\n"
        "View your inbox and manage updates with `/notifications`."
    )


def test_delivery_keeps_the_event_build_label() -> None:
    snapshot = {
        "id": 42,
        "catalogue_name": {
            "formal": {"first_line": "2x2 Door", "second_line": "Observerless"},
            "inline": "Observerless 2x2 Door",
        },
        "status": "pending",
        "ai_generated": True,
    }
    message = NotificationMessage.from_payload(
        NotificationKind.STAFF_BUILD_SUBMITTED, {"build_id": 42, "build_snapshot": snapshot}
    )
    assert "Pending: Observerless 2x2 Door 🤖" in notification_details(message).resolve()


def test_messages_parse_stored_payloads_and_link_to_their_subject() -> None:
    record_id = 33
    entry = {"title_id": record_id, "title": "Fastest door", "base_title": "fastest"}
    gained = NotificationMessage.from_payload(
        NotificationKind.RECORD_GAINED,
        {"build_id": 42, "records": [entry]},
        {42: NotifiedBuild(42, catalogue_name("2x2 Piston Door"))},
    )
    retired = NotificationMessage.from_payload(NotificationKind.RECORD_RETIRED, {"records": [entry, entry]})

    assert gained.build == NotifiedBuild(42, catalogue_name("2x2 Piston Door"))
    assert gained.records == (NotifiedRecord(record_id, None, "Fastest door"),)
    assert gained.href == "/builds/42"
    assert retired.build is None
    assert retired.href is None
