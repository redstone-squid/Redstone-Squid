"""Duration and civil-time fields with adapter-neutral input and prefills."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import UTC, date, tzinfo
from datetime import datetime as DateTimeValue
from datetime import time as TimeValue
from fractions import Fraction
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
from squid_ui.interactions.forms.fields import (
    FormField,
    FormValueError,
    PrefillValue,
    _check_bounds,
    _check_integer_bounds,
    _invalid,
    _prefill,
)

_DURATION = re.compile(r"^(\d+(?:\.\d+)?)\s*([smhdwSMHDW])$")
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

    def __post_init__(self) -> None:
        _check_integer_bounds(self.minimum, self.maximum)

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
            except FormValueError:
                raise
            except ValueError as error:
                _invalid(str(error) or self.chrome.form_duration_format)
        else:
            match = _DURATION.fullmatch(source)
            if match is None:
                _invalid(self.chrome.form_duration_format)
            try:
                quantity = Fraction(match.group(1))
            except ValueError:
                _invalid(self.chrome.form_duration_format)
            value = round(quantity * _DURATION_UNITS[match.group(2).lower()])
        if self.minimum is not None and value < self.minimum:
            minimum = self.minimum
            _invalid(self.chrome.form_duration_minimum(minimum))
        if self.maximum is not None and value > self.maximum:
            maximum = self.maximum
            _invalid(self.chrome.form_duration_maximum(maximum))
        return value

    @override
    def format(self, value: object) -> PrefillValue:
        if isinstance(value, bool) or not isinstance(value, int):
            return _prefill(value)
        for suffix, unit in reversed(_DURATION_UNITS.items()):
            # Zero divides evenly by every unit, but reads best in seconds.
            if value % unit == 0 and (value or unit == 1):
                return f"{value // unit}{suffix}"
        return None


@dataclass(frozen=True, slots=True)
class DateField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](FormField[date, RequiredT]):
    """An ISO-8601 calendar date."""

    minimum: date | None = None
    maximum: date | None = None
    placeholder: TextLike | None = "YYYY-MM-DD"

    def __post_init__(self) -> None:
        # datetime subclasses date, but comparisons and ISO input cannot mix the two.
        if any(isinstance(value, DateTimeValue) for value in (self.minimum, self.maximum, self.default)):
            message = "DateField needs calendar dates. Use datetime.date() to choose the date explicitly."
            raise ValueError(message)
        _check_bounds(self.minimum, self.maximum)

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
        if isinstance(value, date) and not isinstance(value, DateTimeValue):
            return value.isoformat()
        return _prefill(value)


@dataclass(frozen=True, slots=True)
class TimeField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](FormField[TimeValue, RequiredT]):
    """An ISO-8601 wall-clock time without a timezone offset."""

    minimum: TimeValue | None = None
    maximum: TimeValue | None = None
    placeholder: TextLike | None = "HH:MM"

    def __post_init__(self) -> None:
        if any(value is not None and value.tzinfo is not None for value in (self.minimum, self.maximum, self.default)):
            message = "TimeField requires wall-clock times without a timezone"
            raise ValueError(message)
        _check_bounds(self.minimum, self.maximum)

    @override
    def parse(self, raw: object) -> TimeValue | None:
        if self._optional(raw):
            return None
        try:
            value = TimeValue.fromisoformat(str(raw).strip())
        except ValueError:
            _invalid(self.chrome.form_time_format)
        if value.tzinfo is not None:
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
        return value.isoformat() if isinstance(value, TimeValue) and value.tzinfo is None else _prefill(value)


@dataclass(frozen=True, slots=True)
class _InstantField[ValueT, RequiredT: bool](FormField[ValueT, RequiredT]):
    """Resolve local time in the field's zone and compare bounds as UTC instants."""

    timezone: tzinfo | str = UTC
    minimum: DateTimeValue | None = None
    maximum: DateTimeValue | None = None
    placeholder: TextLike | None = "YYYY-MM-DD HH:MM"
    ambiguous: AmbiguousTimeMode = AmbiguousTimeMode.REJECT
    nonexistent: NonexistentTimeMode = NonexistentTimeMode.REJECT

    def __post_init__(self) -> None:
        if not isinstance(self.ambiguous, AmbiguousTimeMode):
            message = f"{type(self).__name__} ambiguous must be an AmbiguousTimeMode"
            raise TypeError(message)
        if not isinstance(self.nonexistent, NonexistentTimeMode):
            message = f"{type(self).__name__} nonexistent must be a NonexistentTimeMode"
            raise TypeError(message)
        for name, bound in (("minimum", self.minimum), ("maximum", self.maximum)):
            if bound is not None and (bound.tzinfo is None or bound.utcoffset() is None):
                message = f"{type(self).__name__} {name} must be aware"
                raise ValueError(message)
        if self.minimum is not None and self.maximum is not None:
            _check_bounds(self.minimum.astimezone(UTC), self.maximum.astimezone(UTC))

    def _resolve(self, raw: object, zone: tzinfo) -> DateTimeValue | None:
        if self._optional(raw):
            return None
        try:
            value = DateTimeValue.fromisoformat(str(raw).strip())
            if value.tzinfo is None:
                value = resolve_local_datetime(value, zone, self.ambiguous, self.nonexistent)
            elif isinstance(self.timezone, str):
                value = resolve_offset_datetime(value, zone)
            instant = value.astimezone(UTC)
        except AmbiguousLocalTimeError:
            _invalid(self.chrome.form_time_ambiguous)
        except NonexistentLocalTimeError:
            _invalid(self.chrome.form_time_nonexistent)
        except InvalidTimezoneOffsetError:
            _invalid(self.chrome.form_timezone_offset_mismatch)
        except ValueError, OverflowError:
            _invalid(self.chrome.form_datetime_format)
        if self.minimum is not None and instant < self.minimum.astimezone(UTC):
            _invalid(self.chrome.form_datetime_minimum(self.minimum.isoformat()))
        if self.maximum is not None and instant > self.maximum.astimezone(UTC):
            _invalid(self.chrome.form_datetime_maximum(self.maximum.isoformat()))
        return value


@dataclass(frozen=True, slots=True)
class DateTimeField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](
    _InstantField[DateTimeValue, RequiredT]
):
    """An ISO-8601 instant. Only naive input uses the configured timezone."""

    timezone: tzinfo = UTC

    @override
    def parse(self, raw: object) -> DateTimeValue | None:
        return self._resolve(raw, self.timezone)

    @override
    def format(self, value: object) -> PrefillValue:
        return value.isoformat() if isinstance(value, DateTimeValue) else _prefill(value)


@dataclass(frozen=True, slots=True)
class ZonedDateTimeField[RequiredT: (Literal[True], Literal[False]) = Literal[True]](
    _InstantField[ZonedDateTime, RequiredT]
):
    """An ISO-8601 instant in an IANA zone. Explicit offsets must agree with the zone."""

    timezone: str = "UTC"
    _zone: tzinfo = dataclass_field(init=False, repr=False, compare=False)

    @override
    def __post_init__(self) -> None:
        super(ZonedDateTimeField, self).__post_init__()
        object.__setattr__(self, "_zone", timezone_from_name(self.timezone))

    @override
    def parse(self, raw: object) -> ZonedDateTime | None:
        value = self._resolve(raw, self._zone)
        return None if value is None else ZonedDateTime(value, self.timezone)

    @override
    def format(self, value: object) -> PrefillValue:
        if not isinstance(value, ZonedDateTime):
            return _prefill(value)
        return value.instant.astimezone(self._zone).isoformat()
