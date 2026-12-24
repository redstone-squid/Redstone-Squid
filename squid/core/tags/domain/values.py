"""Parse and format the scalar values assigned to valued tags."""

from decimal import Decimal, InvalidOperation

from squid.core.errors import ValidationError
from squid.core.tags.domain.models import TagValue, TagValueType
from squid.core.validation import FieldErrorCode, SimpleIssue
from squid_i18n import md_tr

MAX_EXPONENT = 1_000
"""Larger or smaller magnitudes measure nothing, and PostgreSQL rejects the most extreme ones."""


def coerce_assignment_value(display_name: str, kind: TagValueType, raw_value: str | None) -> TagValue:
    """Parse a tag value without converting units.

    Numeric values must be finite decimals of ordinary size in the tag's canonical unit. Boolean
    values accept true/false, yes/no, or 1/0 without regard to letter case.

    Raises:
        ValidationError: The tag takes no value and one was given, or it takes a value
            and `raw_value` is missing, blank, or not of its type.
    """
    if kind is TagValueType.NONE:
        if raw_value not in {None, ""}:
            raise ValidationError(
                md_tr(t"tags-does-not-accept-value = {display_name} does not accept a value."),
                issues=(SimpleIssue(field="value", code=FieldErrorCode.INVALID_VALUE),),
            )
        return None
    if raw_value is None or not raw_value.strip():
        value_type = kind.value
        raise ValidationError(
            md_tr(t"tags-requires-value = {display_name} requires a {value_type} value."),
            issues=(SimpleIssue(field="value", code=FieldErrorCode.REQUIRED),),
        )
    value = raw_value.strip()
    if kind is TagValueType.TEXT:
        return value
    if kind is TagValueType.BOOLEAN:
        normalized = value.casefold()
        if normalized in {"true", "yes", "1"}:
            return True
        if normalized in {"false", "no", "0"}:
            return False
        raise ValidationError(
            md_tr(t"tags-expects-true-false = {display_name} expects true or false."),
            issues=(SimpleIssue(field="value", code=FieldErrorCode.WRONG_TYPE),),
        )
    try:
        numeric = Decimal(value)
    except InvalidOperation:
        numeric = None
    if numeric is None or abs(numeric.adjusted()) > MAX_EXPONENT:
        raise ValidationError(
            md_tr(
                t"tags-expects-number-canonical = {display_name} expects a number in its canonical unit.",
            ),
            issues=(SimpleIssue(field="value", code=FieldErrorCode.WRONG_TYPE),),
        )
    if not numeric.is_finite():
        raise ValidationError(
            md_tr(t"tags-expects-finite-number = {display_name} expects a finite number."),
            issues=(SimpleIssue(field="value", code=FieldErrorCode.INVALID_VALUE),),
        )
    return numeric


def assignment_value(value: TagValue) -> str | None:
    """Format a stored value the way `coerce_assignment_value` reads it back."""
    if value is None:
        return None
    return str(value).lower() if isinstance(value, bool) else str(value)
