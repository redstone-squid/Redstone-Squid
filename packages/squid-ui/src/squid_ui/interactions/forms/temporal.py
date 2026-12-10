"""Duration and civil-time fields with adapter-neutral input and prefills."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import UTC, date, tzinfo
from datetime import datetime as DateTimeValue
from datetime import time as TimeValue
from typing import Literal, override

from squid_ui.content.temporal import (
    AmbiguousLocalTimeError,
    AmbiguousTimeMode,
    InvalidTimezoneOffsetError,
    NonexistentLocalTimeError,
    NonexistentTimeMode,
    ZonedDateTime,
    resolve_local_datetime,
    resolve_offset_datetime,
    timezone_from_name,
)
from squid_ui.content.text import TextLike
from squid_ui.interactions.forms.fields import FormField, PrefillValue, _invalid, _prefill

_DURATION = re.compile(r"^(\d+(?:\.\d+)?)\s*(s|m|h|d|w)$", re.IGNORECASE)
_DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


@dataclass(frozen=True, slots=True)
class DurationField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](FormField[int, RequiredT]):
    """Parse compact durations into integer seconds, with optional inclusive bounds.

    The default grammar accepts one nonnegative decimal quantity followed by s, m, h, d, or w,
    ignoring unit case and surrounding whitespace. Fractional seconds use Python's
    rounding. A custom parser replaces the grammar and reports bad input with ValueError.
    """

    minimum: int | None = None
    maximum: int | None = None
    placeholder: TextLike | None = None
    parser: Callable[[str], int] | None = dataclass_field(default=None, repr=False, compare=False)
    """Replaces the compact-duration grammar; signals bad input with `ValueError`."""

    @override
    def parse(self, raw: object) -> int | None:
        if self._optional(raw):
            return None
        source = str(raw).strip()
        if self.parser is not None:
            # A custom parser states its complaint in the exception; `ValueError` is what a
            # domain parser naturally raises for input the reader can fix.
            try:
                value = self.parser(source)
            except ValueError as error:
                _invalid(str(error) or "Enter a valid duration.")
        else:
            match = _DURATION.fullmatch(source)
            if match is None:
                _invalid(self.chrome.form_duration_format)
            value = round(float(match.group(1)) * _DURATION_UNITS[match.group(2).lower()])
        if self.minimum is not None and value < self.minimum:
            minimum = self.minimum
            _invalid(self.chrome.form_duration_minimum(minimum))
        if self.maximum is not None and value > self.maximum:
            maximum = self.maximum
            _invalid(self.chrome.form_duration_maximum(maximum))
        return value

    @override
    def format(self, value: object) -> PrefillValue:
        if not isinstance(value, int):
            return _prefill(value)
        for suffix, unit in (("w", 604800), ("d", 86400), ("h", 3600), ("m", 60)):
            if value % unit == 0:
                return f"{value // unit}{suffix}"
        return f"{value}s"


@dataclass(frozen=True, slots=True)
class DateField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](FormField[date, RequiredT]):
    """An ISO-8601 calendar date."""

    minimum: date | None = None
    maximum: date | None = None
    placeholder: TextLike | None = "YYYY-MM-DD"

    @override
    def parse(self, raw: object) -> date | None:
        if self._optional(raw):
            return None
        try:
            value = date.fromisoformat(str(raw).strip())
        except ValueError:
            _invalid(self.chrome.form_date_format)
        if self.minimum is not None and value < self.minimum:
            value = self.minimum.isoformat()
            _invalid(self.chrome.form_date_minimum(value))
        if self.maximum is not None and value > self.maximum:
            value = self.maximum.isoformat()
            _invalid(self.chrome.form_date_maximum(value))
        return value

    @override
    def format(self, value: object) -> PrefillValue:
        return value.isoformat() if isinstance(value, date) else _prefill(value)


@dataclass(frozen=True, slots=True)
class TimeField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](FormField[TimeValue, RequiredT]):
    """An ISO-8601 wall-clock time with optional inclusive bounds."""

    minimum: TimeValue | None = None
    maximum: TimeValue | None = None
    placeholder: TextLike | None = "HH:MM"

    @override
    def parse(self, raw: object) -> TimeValue | None:
        if self._optional(raw):
            return None
        try:
            value = TimeValue.fromisoformat(str(raw).strip())
        except ValueError:
            _invalid(self.chrome.form_time_format)
        if self.minimum is not None and value < self.minimum:
            value = self.minimum.isoformat()
            _invalid(self.chrome.form_time_minimum(value))
        if self.maximum is not None and value > self.maximum:
            value = self.maximum.isoformat()
            _invalid(self.chrome.form_time_maximum(value))
        return value

    @override
    def format(self, value: object) -> PrefillValue:
        return value.isoformat() if isinstance(value, TimeValue) else _prefill(value)


@dataclass(frozen=True, slots=True)
class DateTimeField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](FormField[DateTimeValue, RequiredT]):
    """An ISO-8601 instant; naive input is resolved in ``timezone``.

    Ambiguous and nonexistent local times reject by default. Explicitly offset
    input already identifies an instant and does not use the local-time policies.
    """

    timezone: tzinfo = UTC
    minimum: DateTimeValue | None = None
    maximum: DateTimeValue | None = None
    placeholder: TextLike | None = "YYYY-MM-DD HH:MM"
    ambiguous: AmbiguousTimeMode = AmbiguousTimeMode.REJECT
    nonexistent: NonexistentTimeMode = NonexistentTimeMode.REJECT

    def __post_init__(self) -> None:
        if not isinstance(self.ambiguous, AmbiguousTimeMode):
            message = "DateTimeField ambiguous must be an AmbiguousTimeMode"
            raise TypeError(message)
        if not isinstance(self.nonexistent, NonexistentTimeMode):
            message = "DateTimeField nonexistent must be a NonexistentTimeMode"
            raise TypeError(message)
        for name, bound in (("minimum", self.minimum), ("maximum", self.maximum)):
            if bound is not None and (bound.tzinfo is None or bound.utcoffset() is None):
                message = f"DateTimeField {name} must be aware"
                raise ValueError(message)

    @override
    def parse(self, raw: object) -> DateTimeValue | None:
        if self._optional(raw):
            return None
        try:
            value = DateTimeValue.fromisoformat(str(raw).strip())
        except ValueError:
            _invalid(self.chrome.form_datetime_format)
        if value.tzinfo is None or value.utcoffset() is None:
            try:
                value = resolve_local_datetime(value, self.timezone, self.ambiguous, self.nonexistent)
            except AmbiguousLocalTimeError:
                _invalid(self.chrome.form_time_ambiguous)
            except NonexistentLocalTimeError:
                _invalid(self.chrome.form_time_nonexistent)
        instant = value.astimezone(UTC)
        if self.minimum is not None and instant < self.minimum.astimezone(UTC):
            value = self.minimum.isoformat()
            _invalid(self.chrome.form_datetime_minimum(value))
        if self.maximum is not None and instant > self.maximum.astimezone(UTC):
            value = self.maximum.isoformat()
            _invalid(self.chrome.form_datetime_maximum(value))
        return value

    @override
    def format(self, value: object) -> PrefillValue:
        return value.isoformat() if isinstance(value, DateTimeValue) else _prefill(value)


@dataclass(frozen=True, slots=True)
class ZonedDateTimeField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](
    FormField[ZonedDateTime, RequiredT]
):
    """Resolve ISO datetime input in one named IANA timezone.

    Naive input follows the ambiguity and gap policies. Explicit offsets must agree
    with that wall time in the named zone. The result retains the zone and normalizes
    the instant to UTC; optional bounds compare instants inclusively.
    """

    timezone: str = "UTC"
    minimum: DateTimeValue | None = None
    maximum: DateTimeValue | None = None
    placeholder: TextLike | None = "YYYY-MM-DD HH:MM"
    ambiguous: AmbiguousTimeMode = AmbiguousTimeMode.REJECT
    nonexistent: NonexistentTimeMode = NonexistentTimeMode.REJECT

    def __post_init__(self) -> None:
        timezone_from_name(self.timezone)
        if not isinstance(self.ambiguous, AmbiguousTimeMode):
            message = "ZonedDateTimeField ambiguous must be an AmbiguousTimeMode"
            raise TypeError(message)
        if not isinstance(self.nonexistent, NonexistentTimeMode):
            message = "ZonedDateTimeField nonexistent must be a NonexistentTimeMode"
            raise TypeError(message)
        for name, bound in (("minimum", self.minimum), ("maximum", self.maximum)):
            if bound is not None and (bound.tzinfo is None or bound.utcoffset() is None):
                message = f"ZonedDateTimeField {name} must be aware"
                raise ValueError(message)

    @override
    def parse(self, raw: object) -> ZonedDateTime | None:
        if self._optional(raw):
            return None
        try:
            submitted = DateTimeValue.fromisoformat(str(raw).strip())
        except ValueError:
            _invalid(self.chrome.form_datetime_format)
        timezone = timezone_from_name(self.timezone)
        try:
            if submitted.tzinfo is None or submitted.utcoffset() is None:
                resolved = resolve_local_datetime(submitted, timezone, self.ambiguous, self.nonexistent)
            else:
                resolved = resolve_offset_datetime(submitted, timezone)
        except AmbiguousLocalTimeError:
            _invalid(self.chrome.form_time_ambiguous)
        except NonexistentLocalTimeError:
            _invalid(self.chrome.form_time_nonexistent)
        except InvalidTimezoneOffsetError:
            _invalid(self.chrome.form_timezone_offset_mismatch)

        value = ZonedDateTime(resolved, self.timezone)
        if self.minimum is not None and value.instant < self.minimum.astimezone(UTC):
            value = self.minimum.isoformat()
            _invalid(self.chrome.form_datetime_minimum(value))
        if self.maximum is not None and value.instant > self.maximum.astimezone(UTC):
            value = self.maximum.isoformat()
            _invalid(self.chrome.form_datetime_maximum(value))
        return value

    @override
    def format(self, value: object) -> PrefillValue:
        if not isinstance(value, ZonedDateTime):
            return _prefill(value)
        return value.instant.astimezone(timezone_from_name(self.timezone)).isoformat()
