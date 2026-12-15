"""Typed formatting expressions captured by a message's Python template."""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from squid_i18n.errors import DeclarationError

type Numeric = int | float | Decimal
type Option = str | int | bool


@dataclass(frozen=True, slots=True)
class NumberExpression:
    value: Numeric
    options: tuple[tuple[str, Option], ...]


@dataclass(frozen=True, slots=True)
class DateTimeExpression:
    value: date | datetime
    options: tuple[tuple[str, Option], ...]


def NUMBER(
    value: Numeric,
    /,
    *,
    style: Literal["decimal", "percent", "currency"] = "decimal",
    currency: str | None = None,
    currency_display: Literal["symbol", "code", "name"] | None = None,
    use_grouping: bool | None = None,
    minimum_integer_digits: int | None = None,
    minimum_fraction_digits: int | None = None,
    maximum_fraction_digits: int | None = None,
    minimum_significant_digits: int | None = None,
    maximum_significant_digits: int | None = None,
) -> NumberExpression:
    """Defer locale-aware numeric formatting; options must be literals in tr()."""
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        msg = "NUMBER requires an integer, float, or Decimal"
        raise DeclarationError(msg)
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
    if isinstance(value, datetime) and (value.tzinfo is None or value.utcoffset() is None):
        msg = "DATETIME requires an aware datetime"
        raise DeclarationError(msg)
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


def checked_options(function: str, options: Mapping[str, Option | None]) -> tuple[tuple[str, Option], ...]:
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
        _check_number_options(options)
    return tuple((key, option) for key, option in options.items() if option is not None)


def _check_number_options(options: Mapping[str, Option | None]) -> None:
    style = options.get("style", "decimal")
    if style not in ("decimal", "percent", "currency"):
        msg = f"Invalid numeric style: {style}"
        raise DeclarationError(msg)
    currency = options.get("currency")
    if (style == "currency" or currency is not None) and (not isinstance(currency, str) or not currency.strip()):
        msg = "Currency formatting requires a currency code"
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
        if isinstance(option, bool) or not isinstance(option, int) or option < 0:
            msg = f"{name} must be a nonnegative integer"
            raise DeclarationError(msg)
        if option == 0 and not name.endswith("FractionDigits"):
            msg = f"{name} must be positive"
            raise DeclarationError(msg)
        digits[name] = option
    for kind in ("Fraction", "Significant"):
        minimum = digits.get(f"minimum{kind}Digits")
        maximum = digits.get(f"maximum{kind}Digits")
        if minimum is not None and maximum is not None and minimum > maximum:
            msg = f"minimum{kind}Digits exceeds maximum{kind}Digits"
            raise DeclarationError(msg)
