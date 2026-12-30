"""Read the times and time zones people type."""

import re
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from functools import cache
from zoneinfo import ZoneInfo, available_timezones

from whenever import Instant

from squid.core.errors import ValidationError
from squid.core.i18n import tr


class InvalidTimeError(ValidationError):
    """A typed time or time zone could not be understood."""


_OFFSET = re.compile(r"(?:utc|gmt)?\s*([+\-\u2212])(\d{1,2})(?::?([0-5]\d))?", re.IGNORECASE)
_DISCORD_TIMESTAMP = re.compile(r"<t:(-?\d{1,13})(?::[a-z])?>", re.IGNORECASE)
_DELAY = re.compile(r"in\s+((?:\d+(?:\.\d+)?\s*[a-z]+\s*)+)", re.IGNORECASE)
_DELAY_PART = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z]+)", re.IGNORECASE)
_LOCAL_TIME = re.compile(
    r"(today|tomorrow|\d{4}-\d{2}-\d{2})(?:\s+|T)(\d{1,2}):(\d{2})(?::(\d{2}))?(?![\d:])\s*(.*)", re.IGNORECASE
)

_DELAY_UNITS = {
    unit: seconds
    for seconds, units in {
        604800: "w week weeks",
        86400: "d day days",
        3600: "h hr hrs hour hours",
        60: "m min mins minute minutes",
        1: "s sec secs second seconds",
    }.items()
    for unit in units.split()
}

_ABBREVIATIONS = {
    abbreviation: city
    for city, abbreviations in {
        "New York": "et est edt est5edt",
        "Chicago": "ct cst cdt cst6cdt",
        "Denver": "mt mst mdt mst7mdt",
        "Los Angeles": "pt pst pdt pst8pdt",
        "Honolulu": "hst",
        "London": "bst wet west",
        "Berlin": "cet cest met",
        "Athens": "eet eest",
        "Kolkata": "ist",
        "Tokyo": "jst",
        "Sydney": "aest aedt",
    }.items()
    for abbreviation in abbreviations.split()
}
"""Abbreviations that several places share or that ignore daylight saving, with a city to offer instead."""

_REGIONS = frozenset(
    ("Africa", "America", "Antarctica", "Arctic", "Asia", "Atlantic", "Australia", "Europe", "Indian", "Pacific")
)
_NOT_CITIES = frozenset(("north", "south", "west"))


@cache
def _zone_names() -> dict[str, str]:
    """Map lowercase zone names, and the cities they end in, to IANA names.

    `Etc/GMT+1` is left out because it means UTC-1, the opposite of what people expect.
    """
    names = {"utc": "UTC", "gmt": "UTC", "z": "UTC"}
    for name in sorted(available_timezones()):
        region, _, city = name.rpartition("/")
        if region.split("/")[0] in _REGIONS and city.lower() not in _NOT_CITIES:
            names.setdefault(city.lower(), name)
        if region != "Etc" and (region or (name.isalpha() and not name.isupper() and name != "Factory")):
            names[name.lower()] = name
    return names


def parse_zone(text: str) -> tzinfo:
    """Read an IANA name, a city such as "New York", or an offset such as "GMT+1".

    Names give a `ZoneInfo`. Offsets give a fixed `timezone`, with the everyday sign: GMT+1
    is ahead of UTC.

    Raises:
        InvalidTimeError: The zone is unknown, or is an abbreviation that isn't exact.
    """
    text = text.strip()
    if match := _OFFSET.fullmatch(text):
        offset = timedelta(hours=int(match[2]), minutes=int(match[3] or 0))
        if offset <= timedelta(hours=14):
            return timezone(offset if match[1] == "+" else -offset)
    key = re.sub(r"\s+", "_", text.lower())
    if city := _ABBREVIATIONS.get(key):
        raise InvalidTimeError(
            tr(t"time-zone-abbreviation = “{text}” isn't exact. Use a city such as {city} or an offset such as GMT+1.")
        )
    if name := _zone_names().get(key):
        return ZoneInfo(name)
    raise InvalidTimeError(
        tr(t"time-zone-unknown = Unknown time zone “{text}”. Use a city such as Berlin or an offset such as GMT+1.")
    )


def parse_named_zone(text: str) -> str:
    """Read a zone worth saving and return its IANA name. Offsets go wrong when the clocks change.

    Raises:
        InvalidTimeError: The zone is unknown or a fixed offset.
    """
    zone = parse_zone(text)
    if not isinstance(zone, ZoneInfo):
        raise InvalidTimeError(
            tr(t"time-zone-offset-saved = Use a city such as Berlin. Offsets are wrong for part of the year.")
        )
    return zone.key


def parse_time(text: str, zone: tzinfo, now: Instant) -> Instant:
    """Read "in 2h", "tomorrow 18:00", "2027-01-05 18:00" or a Discord timestamp.

    *zone* applies unless the text ends with its own, as in "tomorrow 18:00 GMT+1".
    The result may be in the past.

    Raises:
        InvalidTimeError: The time or its zone can't be read, or the clocks change at that time.
    """
    text = text.strip()
    try:
        if match := _DISCORD_TIMESTAMP.fullmatch(text):
            return Instant.from_timestamp(int(match[1]))
        if match := _DELAY.fullmatch(text):
            parts = _DELAY_PART.findall(match[1])
            return now.add(seconds=round(sum(float(count) * _DELAY_UNITS[unit.lower()] for count, unit in parts)))
        if match := _LOCAL_TIME.fullmatch(text):
            return _local_time(match, zone, now)
    except InvalidTimeError:
        raise
    except ValueError, OverflowError, KeyError:
        pass
    raise InvalidTimeError(
        tr(t"time-invalid = Enter a time such as “in 2h”, “tomorrow 18:00” or “2027-01-05 18:00 GMT+1”.")
    )


def _local_time(match: re.Match[str], zone: tzinfo, now: Instant) -> Instant:
    """Resolve a `_LOCAL_TIME` match. Raises `ValueError` for a date or time that doesn't exist."""
    day, hour, minute, second, own_zone = match.groups()
    if own_zone:
        zone = parse_zone(own_zone)
    today = now.to_stdlib().astimezone(zone).date()
    match day.lower():
        case "today":
            start = today
        case "tomorrow":
            start = today + timedelta(days=1)
        case _:
            start = date.fromisoformat(day)
    local = datetime(start.year, start.month, start.day, int(hour), int(minute), int(second or 0), tzinfo=zone)
    # The two folds differ only when the clocks skip or repeat this time.
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        raise InvalidTimeError(
            tr(t"time-clocks-change = The clocks change at that time. Pick another, or add an offset such as GMT+1.")
        )
    return Instant(local.astimezone(UTC))
