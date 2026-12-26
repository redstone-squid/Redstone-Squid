"""Frontier gains survive outbox delivery with their published measurements."""

import json

from squid.bot.notification_text import notification_details
from squid.core.notifications.domain import NotificationKind, NotificationMessage
from squid.core.notifications.infrastructure.repository import _record_changes, _record_entry, _RecordGain
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.events import (
    FrontierGain,
    FrontierGainKind,
    PublishedPerformance,
    RecordChange,
    RecordChangeKind,
    RecordRunPublished,
)
from squid.core.records.domain.frontier import FrontierPoint
from tests.support.catalogue import catalogue_name


def test_new_performance_displaces_two_points_and_keeps_endpoint_results() -> None:
    small = FrontierPoint(40, (16,), (1,), ())
    fast = FrontierPoint(120, (4,), (2,), ())
    previous = (small, FrontierPoint(80, (10,), (3,), ()), FrontierPoint(100, (8,), (4,), ()), fast)
    current = (small, FrontierPoint(75, (8,), (5,), ()), fast)

    gains = FrontierGain.compare(previous, current, ())
    assert gains == (
        FrontierGain(
            5,
            FrontierGainKind.IMPROVED,
            PublishedPerformance(75, (8,)),
            (PublishedPerformance(80, (10,)), PublishedPerformance(100, (8,))),
        ),
    )
    record = _RecordGain(
        9,
        5,
        catalogue_name("3x6 frontier"),
        "frontier",
        CategoryIdentity(DoorShape("3x6", "Door")),
        frontier_gains=gains,
    )
    message = NotificationMessage.from_payload(
        NotificationKind.RECORD_GAINED, {"build_id": 5, "records": [_record_entry(record)]}
    )
    assert "Displaced ~~80 blocks · 10 gt~~, ~~100 blocks · 8 gt~~" in notification_details(message).resolve()
    assert FrontierGain.compare(current, current, ()) == ()


def test_update_classifies_measurements_even_if_the_holder_stays_the_same() -> None:
    initial = FrontierPoint(75, (8, None), (5,), ())
    improved = FrontierPoint(75, (8, 2), (5,), ())
    (gain,) = FrontierGain.compare([initial], [improved], [(5, 75, (8, None))])
    assert gain.kind == FrontierGainKind.IMPROVED
    assert gain.displaced == (PublishedPerformance(75, (8, None)),)


def test_previously_beaten_performance_becomes_current_after_withdrawal() -> None:
    initial = FrontierPoint(75, (8,), (5,), ())
    exposed = FrontierPoint(80, (10,), (6,), ())
    gains = FrontierGain.compare([initial], [exposed], [(6, 80, (10,))])
    assert gains == (FrontierGain(6, FrontierGainKind.RESTORED, PublishedPerformance(80, (10,))),)


def test_later_tie_is_quiet_and_equal_date_credit_goes_to_the_new_holder() -> None:
    initial = FrontierPoint(75, (8,), (5,), ())
    later = FrontierPoint(75, (8,), (5,), (6,))
    shared = FrontierPoint(75, (8,), (5, 6), ())
    assert FrontierGain.compare([initial], [later], ()) == ()
    assert FrontierGain.compare([later], [shared], ()) == (
        FrontierGain(6, FrontierGainKind.ATTRIBUTED, PublishedPerformance(75, (8,))),
    )


def test_restoration_metrics_and_attribution_reach_the_inbox_and_dm() -> None:
    point = PublishedPerformance(80, (10, None))
    other_point = PublishedPerformance(None, (8, 2))
    changes = (
        FrontierGain(6, FrontierGainKind.RESTORED, point, (PublishedPerformance(80, (None, None)),)),
        FrontierGain(6, FrontierGainKind.ATTRIBUTED, other_point),
    )
    event = RecordRunPublished(1, "door", (RecordChange(9, RecordChangeKind.FRONTIER_CHANGED, (6,), (6,), changes),))
    [change] = _record_changes(json.loads(json.dumps(event.payload())))
    gains = change.frontier_gains
    assert gains == changes
    assert change.releases is None
    record = _RecordGain(
        9,
        6,
        catalogue_name("3x6 frontier"),
        "frontier",
        CategoryIdentity(DoorShape("3x6", "Door")),
        frontier_gains=gains,
    )
    message = NotificationMessage.from_payload(
        NotificationKind.RECORD_GAINED,
        json.loads(json.dumps({"build_id": 6, "records": [_record_entry(record)]})),
    )

    assert message.records[0].frontier_gains == changes
    rendered = notification_details(message).resolve()
    assert "Now on the frontier · 80 blocks · 10 gt" in rendered
    assert "Displaced ~~80 blocks · Timing unknown~~" in rendered
    assert "Holder credit updated · Volume unknown · 8 gt" in rendered
