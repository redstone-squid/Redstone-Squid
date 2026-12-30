"""Notification filter and delivery rendering contracts."""

from decimal import Decimal
from uuid import UUID

import pytest

from squid.bot.notification_text import notification_details
from squid.bot.notifications_cog import render_delivery
from squid.core.builds.domain.opening_filter import DoorOpeningFilter
from squid.core.filters import MatchMode
from squid.core.notifications import PendingNotificationDelivery, RecordSubscriptionFilter, TagPredicate
from squid.core.notifications.domain import (
    NotificationKind,
    NotificationMessage,
    NotifiedBuild,
    NotifiedRecord,
    SubscriptionKind,
    SubscriptionTarget,
)
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, PatternShape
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

    rendered = str(render_delivery(delivery, "https://example.test").layout.to_components())

    assert "Awaiting review: Build #42" in rendered
    assert "https://example.test" not in rendered


def test_delivery_keeps_the_event_build_label() -> None:
    snapshot = {
        "id": 42,
        "catalogue_name": {
            "formal": {"first_line": "2x2 Door", "second_line": "Observerless"},
            "inline": "Observerless 2x2 Door",
        },
        "status": "pending",
    }
    message = NotificationMessage.from_payload(
        NotificationKind.STAFF_BUILD_SUBMITTED, {"build_id": 42, "build_snapshot": snapshot}
    )
    assert notification_details(message).resolve() == "Awaiting review: Observerless 2x2 Door"


def test_messages_parse_stored_payloads_and_link_to_their_subject() -> None:
    record_id = 33
    entry = {"record_id": record_id, "title": "Fastest door", "base_title": "fastest"}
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


def test_exact_tag_matching_does_not_cross_boolean_and_numeric_types() -> None:
    numeric = TagPredicate(1, "exact", 1)
    assert numeric.matches({1: Decimal("1")})
    assert TagPredicate(1, "exact", "1.0").matches({1: Decimal("1")})
    assert not numeric.matches({1: True})
    assert not numeric.matches({1: "1"})
    boolean = TagPredicate(1, "exact", value=True)
    assert boolean.matches({1: True})
    assert not boolean.matches({1: Decimal("1")})


def test_door_size_filters_match_only_records_of_that_opening() -> None:
    def matches(record_filter: RecordSubscriptionFilter, shape: DoorShape | PatternShape) -> bool:
        return record_filter.matches(CategoryIdentity(shape), "fastest", frozenset({"all_time"}), {})

    three = RecordSubscriptionFilter(door_sizes=frozenset({"3x3x1"}))
    assert matches(three, DoorShape("3x3", "Door"))
    assert not matches(three, DoorShape("3x3x2", "Door"))
    assert not matches(three, PatternShape((), (3, 3, 1)))

    squares = RecordSubscriptionFilter(opening=DoorOpeningFilter.parse("3-5x3+, square"))
    assert RecordSubscriptionFilter.from_dict(squares.as_dict()) == squares
    assert squares.summary({}).resolve() == "3-5x3+, square"
    assert matches(squares, DoorShape("4x4x2", "Door"))
    assert not matches(squares, DoorShape("4x3", "Door"))
    assert not matches(squares, DoorShape("6x6", "Door"))
    assert not matches(squares, PatternShape((), (4, 4, 2)))


def test_any_tag_filter_round_trips_and_accepts_one_matching_predicate() -> None:
    category = CategoryIdentity(DoorShape("3x3", "Door"))
    tags = (TagPredicate(1), TagPredicate(2, "exact", 3))
    selected = RecordSubscriptionFilter(tags=tags, tag_match=MatchMode.ANY)
    assert RecordSubscriptionFilter.from_dict(selected.as_dict()) == selected
    assert selected.matches(category, "fastest", frozenset(), {2: Decimal(3)})
    assert not selected.matches(category, "fastest", frozenset(), {2: Decimal(4)})
    assert not RecordSubscriptionFilter(tags=tags).matches(category, "fastest", frozenset(), {2: Decimal(3)})
