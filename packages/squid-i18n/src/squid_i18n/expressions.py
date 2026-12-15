"""Typed formatting expressions captured by a message's Python template."""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from squid_i18n.errors import DeclarationError

type Numeric = int | float | Decimal
type Option = str | int | bool

# Fluent exposes the digit options from Intl.NumberFormat.
MAX_FRACTION_DIGITS = 100
MAX_SIGNIFICANT_DIGITS = 21


@dataclass(frozen=True, slots=True)
class NumberExpression:
    value: Numeric
    options: tuple[tuple[str, Option], ...]


@dataclass(frozen=True, slots=True)
class DateTimeExpression:
    value: date | datetime
    options: tuple[tuple[str, Option], ...]


def capture_number(value: Numeric) -> Numeric:
    """Keep the numeric value independent of subclass formatting and equality."""
    if type(value) in (int, float, Decimal, bool):
        return value
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, float):
        return float.__float__(value)
    return Decimal(value)


def NUMBER(
    value: Numeric,
    /,
    *,
    style: Literal["decimal", "percent", "currency"] | None = None,
    currency: str | None = None,
    currency_display: Literal["symbol", "code", "name"] | None = None,
    use_grouping: bool | None = None,
    minimum_integer_digits: int | None = None,
    minimum_fraction_digits: int | None = None,
    maximum_fraction_digits: int | None = None,
    minimum_significant_digits: int | None = None,
    maximum_significant_digits: int | None = None,
) -> NumberExpression:
    """Defer numeric formatting. A currency code implies currency style."""
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        msg = "NUMBER requires an integer, float, or Decimal"
        raise DeclarationError(msg)
    value = capture_number(value)
    if (isinstance(value, float) and not math.isfinite(value)) or (
        isinstance(value, Decimal) and not value.is_finite()
    ):
        msg = "NUMBER requires a finite value"
        raise DeclarationError(msg)
    options: dict[str, Option | None] = {
        "style": style,
        "currency": currency,
        "currencyDisplay": currency_display,
        "useGrouping": use_grouping,
        "minimumIntegerDigits": minimum_integer_digits,
        "minimumFractionDigits": minimum_fraction_digits,
        "maximumFractionDigits": maximum_fraction_digits,
        "minimumSignificantDigits": minimum_significant_digits,
        "maximumSignificantDigits": maximum_significant_digits,
    }
    return NumberExpression(value, checked_options("NUMBER", options))


def DATETIME(
    value: date | datetime,
    /,
    *,
    date_style: Literal["full", "long", "medium", "short"] | None = None,
    time_style: Literal["full", "long", "medium", "short"] | None = None,
    time_zone: str | None = None,
) -> DateTimeExpression:
    """Defer date/time formatting without changing Discord timestamp semantics."""
    if not isinstance(value, date):
        msg = "DATETIME requires a date or datetime"
        raise DeclarationError(msg)
    if isinstance(value, datetime):
        zone = value.tzinfo
        offset = value.utcoffset()
        if zone is None or offset is None:
            msg = "DATETIME requires an aware datetime"
            raise DeclarationError(msg)
        # Custom tzinfo objects can be mutable or unhashable. Preserve the
        # instant and the zone name in effect at capture, including DST folds.
        if type(zone) not in (timezone, ZoneInfo):
            name = value.tzname()
            zone = timezone(offset, name) if name is not None else timezone(offset)
        if type(value) is not datetime or zone is not value.tzinfo:
            value = datetime.combine(value.date(), value.timetz(), tzinfo=zone)
    elif type(value) is not date:
        value = date.fromordinal(value.toordinal())
    if time_style is not None and not isinstance(value, datetime):
        msg = "A time style requires a datetime"
        raise DeclarationError(msg)
    options = {"dateStyle": date_style, "timeStyle": time_style, "timeZone": time_zone}
    return DateTimeExpression(value, checked_options("DATETIME", options))


OPTION_NAMES = {
    "NUMBER": {
        "style": "style",
        "currency": "currency",
        "currency_display": "currencyDisplay",
        "use_grouping": "useGrouping",
        "minimum_integer_digits": "minimumIntegerDigits",
        "minimum_fraction_digits": "minimumFractionDigits",
        "maximum_fraction_digits": "maximumFractionDigits",
        "minimum_significant_digits": "minimumSignificantDigits",
        "maximum_significant_digits": "maximumSignificantDigits",
    },
    "DATETIME": {"date_style": "dateStyle", "time_style": "timeStyle", "time_zone": "timeZone"},
}
DEVELOPER_OPTIONS = frozenset({"style", "currency", "timeZone"})


def checked_options(
    function: str, options: Mapping[str, Option | None], *, fluent: bool = False
) -> tuple[tuple[str, Option], ...]:
    """Validate literal formatting options independently of the captured value."""
    if not options:
        return ()
    if function == "DATETIME":
        for name in ("dateStyle", "timeStyle"):
            if options.get(name) not in (None, "full", "long", "medium", "short"):
                msg = f"Invalid {name}: {options[name]}"
                raise DeclarationError(msg)
        zone = options.get("timeZone")
        if zone is not None:
            if not isinstance(zone, str):
                msg = "timeZone requires an IANA time zone name"
                raise DeclarationError(msg)
            try:
                ZoneInfo(zone)
            except (ValueError, ZoneInfoNotFoundError) as error:
                msg = f"Unknown time zone: {zone}"
                raise DeclarationError(msg) from error
    else:
        options = _number_options(options, fluent=fluent)
    return tuple((key, option) for key, option in options.items() if option is not None)


def _number_options(options: Mapping[str, Option | None], *, fluent: bool) -> Mapping[str, Option | None]:
    currency = options.get("currency")
    style = options.get("style")
    if style is None:
        style = "currency" if not fluent and currency is not None else "decimal"
        if not fluent:
            options = {**options, "style": style}
    if style not in ("decimal", "percent", "currency"):
        msg = f"Invalid numeric style: {style}"
        raise DeclarationError(msg)
    if style == "currency":
        if not isinstance(currency, str) or len(currency) != 3 or not currency.isascii() or not currency.isalpha():
            msg = "Currency formatting requires a three-letter currency code"
            raise DeclarationError(msg)
        options = {**options, "currency": currency.upper()}
    elif not fluent and (currency is not None or options.get("currencyDisplay") is not None):
        # A Fluent resource inherits its numeric style from the Python binding.
        msg = "Currency options require a currency code and currency style"
        raise DeclarationError(msg)
    if options.get("currencyDisplay") not in (None, "symbol", "code", "name"):
        msg = "currencyDisplay must be symbol, code or name"
        raise DeclarationError(msg)
    grouping = options.get("useGrouping")
    if grouping is not None and not isinstance(grouping, bool):
        msg = "useGrouping must be a boolean"
        raise DeclarationError(msg)
    digits: dict[str, int] = {}
    for name, option in options.items():
        if option is None or not name.endswith("Digits"):
            continue
        low, high = (0, MAX_FRACTION_DIGITS) if name.endswith("FractionDigits") else (1, MAX_SIGNIFICANT_DIGITS)
        if isinstance(option, bool) or not isinstance(option, int) or not low <= option <= high:
            msg = f"{name} must be an integer between {low} and {high}"
            raise DeclarationError(msg)
        digits[name] = option
    for kind in ("Fraction", "Significant"):
        minimum = digits.get(f"minimum{kind}Digits")
        maximum = digits.get(f"maximum{kind}Digits")
        if minimum is not None and maximum is not None and minimum > maximum:
            msg = f"minimum{kind}Digits exceeds maximum{kind}Digits"
            raise DeclarationError(msg)
    return options
