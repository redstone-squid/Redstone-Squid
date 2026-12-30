"""Typed times resolve to the instant the person meant, or say what to fix."""

import pytest
from whenever import Instant

from squid.core.times import InvalidTimeError, parse_named_zone, parse_time, parse_zone

NOW = Instant.from_utc(2027, 1, 4, 23, 30)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("in 1h 30m", Instant.from_utc(2027, 1, 5, 1)),
        # It is already the 5th in Berlin.
        ("tomorrow 18:00", Instant.from_utc(2027, 1, 6, 17)),
        ("2027-01-05 18:00 GMT+3", Instant.from_utc(2027, 1, 5, 15)),
        ("2027-07-05 18:00 new york", Instant.from_utc(2027, 7, 5, 22)),
        ("2027-10-31 02:30 +02:00", Instant.from_utc(2027, 10, 31, 0, 30)),
        ("<t:1800000000:R>", Instant.from_timestamp(1800000000)),
    ],
)
def test_a_time_uses_its_own_zone_before_the_default(text: str, expected: Instant) -> None:
    assert parse_time(text, parse_zone("berlin"), NOW) == expected


@pytest.mark.parametrize(
    "text", ["soon", "in 5 parsecs", "2027-02-30 18:00", "2027-03-28 02:30", "2027-10-31 02:30", "today 18:00 PST"]
)
def test_an_unreadable_or_ambiguous_time_is_refused(text: str) -> None:
    with pytest.raises(InvalidTimeError):
        parse_time(text, parse_zone("berlin"), NOW)


@pytest.mark.parametrize("text", ["GMT+1", "Etc/GMT+1", "IST"])
def test_only_exact_named_zones_can_be_saved(text: str) -> None:
    with pytest.raises(InvalidTimeError):
        parse_named_zone(text)
