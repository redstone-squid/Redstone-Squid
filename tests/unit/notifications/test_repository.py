"""Notification materialization matching contracts."""

import re
from decimal import Decimal
from typing import cast

from sqlalchemy import CheckConstraint
from sqlalchemy.dialects.postgresql import dialect

from squid.core.builds.domain.opening_filter import DoorOpeningFilter
from squid.core.filters import MatchMode
from squid.core.notifications.domain import NotificationKind, RecordSubscriptionFilter, SubscriptionKind, TagPredicate
from squid.core.notifications.infrastructure.repository import _exact_value, _filter_matches, _RecordGain
from squid.core.notifications.models import InboxNotification, NotificationSubscription
from squid.core.persistence.types import StrEnumText
from tests.support.catalogue import catalogue_name
from tests.support.schema import model_table


def test_exact_tag_matching_does_not_cross_boolean_and_numeric_types() -> None:
    assert _exact_value(Decimal("1"), 1) is True
    assert _exact_value(Decimal("1"), "1.0") is True
    assert _exact_value(Decimal("1"), expected=True) is False
    assert _exact_value(stored=True, expected=True) is True
    assert _exact_value(stored=True, expected=1) is False
    assert _exact_value("1", 1) is False


def test_door_size_filters_match_only_records_of_that_opening() -> None:
    def gain(door_size: str | None, kind: str = "door") -> _RecordGain:
        return _RecordGain(1, 2, catalogue_name("Fastest door"), "fastest", kind, door_size, edition="Java")

    three = RecordSubscriptionFilter(door_sizes=frozenset({"3x3"}))

    assert _filter_matches(three, gain("3x3"), {})
    assert not _filter_matches(three, gain("3x3x2"), {})
    assert not _filter_matches(three, gain(None, "extender"), {})

    squares = RecordSubscriptionFilter(opening=DoorOpeningFilter.parse("3-5x3+, square"))
    assert RecordSubscriptionFilter.from_dict(squares.as_dict()) == squares
    assert squares.summary({}).resolve() == "3-5x3+, square"
    assert _filter_matches(squares, gain("4x4x2"), {})
    assert not _filter_matches(squares, gain("4x3"), {})
    assert not _filter_matches(squares, gain("6x6"), {})
    assert not _filter_matches(squares, gain(None, "extender"), {})


def test_any_tag_filter_round_trips_and_accepts_one_matching_predicate() -> None:
    gain = _RecordGain(1, 2, catalogue_name("Fastest door"), "fastest", "door", "3x3", edition="Java")
    tags = (TagPredicate(1), TagPredicate(2, "exact", 3))
    selected = RecordSubscriptionFilter(tags=tags, tag_match=MatchMode.ANY)
    assert RecordSubscriptionFilter.from_dict(selected.as_dict()) == selected
    assert _filter_matches(selected, gain, {2: Decimal(3)})
    assert not _filter_matches(selected, gain, {2: Decimal(4)})
    assert not _filter_matches(RecordSubscriptionFilter(tags=tags), gain, {2: Decimal(3)})


def test_persisted_kind_checks_are_total_over_domain_enums() -> None:
    constraints = {
        constraint.name: str(constraint.sqltext)
        for model in (InboxNotification, NotificationSubscription)
        for constraint in model_table(model).constraints
        if constraint.name is not None and isinstance(constraint, CheckConstraint)
    }

    assert set(re.findall(r"'([^']+)'", constraints["notifications_kind_check"])) == {
        kind.value for kind in NotificationKind
    }
    assert set(re.findall(r"'([^']+)'", constraints["notification_subscriptions_kind_check"])) == {
        kind.value for kind in SubscriptionKind
    }


def test_persisted_kinds_are_mapped_back_to_domain_enums() -> None:
    notification_type = cast(StrEnumText[NotificationKind], InboxNotification.kind.type)
    subscription_type = cast(StrEnumText[SubscriptionKind], NotificationSubscription.kind.type)

    assert notification_type.process_result_value("build_confirmed", dialect()) is NotificationKind.BUILD_CONFIRMED
    assert subscription_type.process_result_value("creator", dialect()) is SubscriptionKind.CREATOR
