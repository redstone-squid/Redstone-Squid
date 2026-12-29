"""Resolve immutable catalog snapshots with output-time escaping."""

import logging
import re
import sys
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Context, Decimal, localcontext
from functools import lru_cache, wraps
from typing import Self, override
from zoneinfo import ZoneInfo

from babel import Locale, UnknownLocaleError
from babel.numbers import NumberPattern, get_currency_name, get_currency_precision, get_currency_unit_pattern
from fluent_compiler.compiler import CompiledFtl, compile_messages
from fluent_compiler.resource import FtlResource
from fluent_compiler.types import FluentNone, FluentNumber, fluent_date, fluent_number

from squid_i18n import parsing, text, tree
from squid_i18n.compiler import parse_resource, supplement
from squid_i18n.errors import CatalogError, ResolutionError
from squid_i18n.expressions import (
    MAX_FRACTION_DIGITS,
    MAX_SIGNIFICANT_DIGITS,
    DateTimeExpression,
    NumberExpression,
    Option,
)

logger = logging.getLogger(__name__)

# A caller's arithmetic policy must not change the same message's wording.
_NUMBER_CONTEXT = Context(prec=MAX_FRACTION_DIGITS + 4)


@lru_cache(maxsize=2048)
def _warn_translation(key: str, locale: str) -> None:
    logger.warning("Fluent translation of %s in %s failed; falling back to English", key, locale)


class _Binding(str):
    """An interpolation string: selectors see its original value, output escapes it."""


class _SafeText(str):
    """Fluent output retaining authored strings separately from captured nodes."""

    parts: tuple[str | tree.Node, ...]

    def __new__(cls, value: str, parts: tuple[str | tree.Node, ...] | None = None) -> Self:
        result = super().__new__(cls, value)
        result.parts = (value,) if parts is None else parts
        return result


class _Fragment(_SafeText):
    """A translated message passed to another message; selectors match its message ID.

    Translators cannot see the grammar of a resolved word, so a selector such as
    ``{ $name -> [search-field-width] ... }`` lets them inflect or agree with it.
    """

    message_id: str

    def __new__(cls, value: str, parts: tuple[str | tree.Node, ...], message_id: str) -> Self:
        result = super().__new__(cls, value, parts)
        result.message_id = message_id
        return result

    # Fluent compiles variant matching to ``==``; output still uses the resolved text.
    @override
    def __eq__(self, other: object) -> bool:
        return self.message_id == other

    @override
    def __ne__(self, other: object) -> bool:
        return self.message_id != other

    @override
    def __hash__(self) -> int:
        return hash(self.message_id)


class _Escaper:
    output_type: type[_SafeText] = _SafeText
    use_isolating: bool = False
    name: str = "squid-text"

    def select(self, message_id: str, **kwargs: object) -> bool:
        return True

    def escape(self, unescaped: str, /) -> _SafeText:
        if isinstance(unescaped, _SafeText):
            return unescaped
        return (
            _SafeText(unescaped, (tree.literal(unescaped),))
            if isinstance(unescaped, _Binding)
            else _SafeText(unescaped)
        )

    def mark_escaped(self, value: str, /) -> _SafeText:
        return _SafeText(value)

    def join(self, parts: Sequence[_SafeText], /) -> _SafeText:
        return _SafeText("".join(parts), tuple(part for output in parts for part in output.parts))


class _Localized(FluentNumber):
    """Keep number display and plural selection consistent."""

    def _significant(self, *, percent: bool = False) -> tuple[Decimal, int]:
        # Count places after rounding. A carry can change the exponent, as
        # when 0.0999 rounds to 0.1. Fluent still matches exact variants on self.
        with localcontext(prec=self.options.maximumSignificantDigits or MAX_SIGNIFICANT_DIGITS):
            rounded = Decimal(str(self)).normalize()
        displayed = rounded.scaleb(2) if percent and rounded else rounded
        exponent = displayed.as_tuple().exponent
        assert isinstance(exponent, int)
        minimum = self.options.minimumSignificantDigits or 1
        return rounded, max(0, -exponent, minimum - displayed.adjusted() - 1)

    @override
    def plural_operand(self) -> Decimal | float | int:
        fmt = self.options
        if fmt.maximumSignificantDigits is not None:
            rounded, places = self._significant()
            return rounded.quantize(Decimal(1).scaleb(-places))
        if fmt.style == "decimal" and fmt.minimumFractionDigits is None and fmt.maximumFractionDigits is None:
            # The default decimal pattern drops trailing zeros and rounds to
            # three places. Exact numeric variants still see the original value.
            return Decimal(str(self)).quantize(Decimal("0.001")).normalize()
        return super().plural_operand()

    @override
    def _apply_options(self, pattern: NumberPattern) -> NumberPattern:
        formatted = super()._apply_options(pattern)
        if not self.options.useGrouping:
            # Babel's ungrouped pattern still inserts separators every 1,000 digits.
            formatted.grouping = (sys.maxsize, sys.maxsize)
        return formatted

    @override
    def format(self, locale: Locale) -> str:
        fmt = self.options
        if fmt.maximumSignificantDigits is not None:
            # Give Babel an ordinary fixed-precision pattern. Its significant
            # pattern also groups digits when formatting a plural operand.
            rounded, places = self._significant(percent=fmt.style == "percent")
            amount = _LocalizedDecimal(rounded)
            amount.options = replace(
                fmt,
                minimumSignificantDigits=None,
                maximumSignificantDigits=None,
                minimumFractionDigits=places,
                maximumFractionDigits=places,
            )
            return amount.format(locale)
        if fmt.style != "currency":
            return super().format(locale)
        currency = fmt.currency
        assert currency is not None
        digits = get_currency_precision(currency)
        named = fmt.currencyDisplay == "name"
        # Fluent uses two digits for symbols and ignores custom precision
        # for names. Apply defaults at display time to preserve selectors.
        assert isinstance(self, int | float | Decimal)
        amount = type(self)(
            self,
            style="decimal" if named else "currency",
            minimumFractionDigits=digits if fmt.minimumFractionDigits is None else fmt.minimumFractionDigits,
            maximumFractionDigits=digits if fmt.maximumFractionDigits is None else fmt.maximumFractionDigits,
        )
        value = FluentNumber.format(amount, locale)
        if not named:
            return value
        count = amount.plural_operand()
        pattern = get_currency_unit_pattern(currency, count=count, locale=locale)
        return pattern.format(value, get_currency_name(currency, count=count, locale=locale))


# Keep the original numeric type for Fluent's exact-match variants.
class _LocalizedInt(_Localized, int): ...


class _LocalizedFloat(_Localized, float): ...


class _LocalizedDecimal(_Localized, Decimal): ...


@wraps(fluent_number)
def _number(value: object, **options: Option) -> FluentNone | FluentNumber:
    # Preserve Fluent's argument spec. When one bound is omitted, its default
    # must leave room for the other. Otherwise Babel rounds before padding.
    number = fluent_number(value, **options)
    if not options or not isinstance(number, FluentNumber):
        return number
    # Fluent allocates fresh options only when passed explicit arguments.
    fmt = number.options
    if fmt.minimumSignificantDigits is not None and fmt.maximumSignificantDigits is None:
        fmt.maximumSignificantDigits = MAX_SIGNIFICANT_DIGITS
    if fmt.style == "currency":
        assert fmt.currency is not None
        digits = get_currency_precision(fmt.currency)
        if fmt.minimumFractionDigits is not None and fmt.maximumFractionDigits is None:
            fmt.maximumFractionDigits = max(fmt.minimumFractionDigits, digits)
        elif fmt.minimumFractionDigits is None and fmt.maximumFractionDigits is not None:
            fmt.minimumFractionDigits = min(fmt.maximumFractionDigits, digits)
    elif fmt.minimumFractionDigits is not None and fmt.maximumFractionDigits is None:
        fmt.maximumFractionDigits = max(fmt.minimumFractionDigits, 3 if fmt.style == "decimal" else 0)

    if (
        fmt.style == "currency"
        or fmt.maximumSignificantDigits is not None
        or not fmt.useGrouping
        or isinstance(number, float | Decimal)
    ):
        if isinstance(number, int):
            return _LocalizedInt(number)
        if isinstance(number, float):
            return _LocalizedFloat(number)
        assert isinstance(number, Decimal)
        return _LocalizedDecimal(number)
    return number


def compile_catalog(locale: str, resources: tuple[str, ...]) -> CompiledFtl:
    result = _catalog(locale, resources)
    if isinstance(result, str):
        raise CatalogError(result)
    return result


@lru_cache(maxsize=64)
def _catalog(locale: str, resources: tuple[str, ...]) -> CompiledFtl | str:
    try:
        # Fluent silently overwrites duplicate attributes. Only reparse
        # files that can have them.
        for source in resources:
            if re.search(r"(?m)^[ \t]*\.", source):
                parse_resource(source)
        return _compile(locale, resources)
    except CatalogError as error:
        # Cache the diagnostic without retaining the traceback or recompiling
        # a broken snapshot for every message on a page.
        return str(error)


@lru_cache(maxsize=2048)
def _compile_source(source: str) -> CompiledFtl | None:
    # Each declaration is already validated. Keep these small, self-contained
    # messages separate from full catalogs so a long page cannot evict them.
    try:
        return _compile("en", (source,))
    except CatalogError:
        # A reference to another message or term needs the English resources.
        return None


def _compile(locale: str, resources: tuple[str, ...]) -> CompiledFtl:
    try:
        compiled = compile_messages(
            locale,
            [FtlResource.from_string(resource) for resource in resources],
            use_isolating=False,
            functions={"NUMBER": _number},
            escapers=[_Escaper()],
        )
    except UnknownLocaleError as error:
        msg = f"Unsupported Fluent locale: {locale}"
        raise CatalogError(msg) from error
    if compiled.errors:
        raise CatalogError(
            "Invalid Fluent catalog: " + "; ".join(f"{identifier}: {error}" for identifier, error in compiled.errors)
        )
    return compiled


def _arguments(message: text._Translation, localization: text.Localization) -> dict[str, object]:
    args: dict[str, object] = {}
    for name, value in message.bindings:
        if isinstance(value, text.Text):
            resolved = value.document(localization)
            parts = (tree.Node("sequence", children=resolved.nodes),)
            declaration = value.declaration
            args[name] = (
                _SafeText(resolved.plain(), parts)
                if declaration is None
                else _Fragment(resolved.plain(), parts, declaration.identifier)
            )
        elif isinstance(value, NumberExpression):
            args[name] = _number(value.value, **dict(value.options))
        elif isinstance(value, DateTimeExpression):
            options: dict[str, object] = dict(value.options)
            zone = options.get("timeZone")
            if isinstance(zone, str):
                options["timeZone"] = ZoneInfo(zone)
            instant = value.value
            if isinstance(instant, datetime) and instant.fold:
                # Fluent rebuilds datetimes without the fold bit. Keep the second
                # occurrence of a repeated hour by converting the instant first.
                options.setdefault("timeZone", instant.tzinfo)
                instant = instant.astimezone(UTC)
            args[name] = fluent_date(instant, **options)
        elif isinstance(value, bool):
            args[name] = "true" if value else "false"
        elif isinstance(value, float):
            args[name] = _LocalizedFloat(value)
        elif isinstance(value, Decimal):
            args[name] = _LocalizedDecimal(value)
        elif isinstance(value, int | date):
            args[name] = value
        else:
            assert isinstance(value, str)
            args[name] = _Binding(value)
    return args


def render_message(message: text._Translation, localization: text.Localization) -> text._Document:
    declaration = message.declaration
    assert declaration is not None
    if message.selected_attribute is None and not declaration.has_value:
        msg = f"{declaration.identifier} has attributes but no message value"
        raise ResolutionError(msg)
    key = declaration.identifier + ("." + message.selected_attribute if message.selected_attribute else "")
    locale = localization.locale or "en"
    source_catalog = localization.source_resources
    if locale == "en" and not source_catalog:
        source_catalog = localization.resources
    candidates = (("en", source_catalog),)
    if localization.resources and (locale != "en" or localization.resources != source_catalog):
        candidates = ((locale, localization.resources), *candidates)
    for index, (candidate, resources) in enumerate(candidates):
        fallback = index == len(candidates) - 1
        try:
            compiled = compile_catalog(candidate, resources)
            if fallback and key not in compiled.message_functions:
                source = _compile_source(declaration.source)
                if source is None or any(name in compiled.message_functions for name in source.message_functions):
                    # An attribute may reference the catalog's version of the message.
                    compiled = compile_catalog("en", supplement(resources, declaration))
                else:
                    compiled = source
            function = compiled.message_functions.get(key)
            if function is None:
                # Catalogs translate a subset of the source; the rest is expected to read in English.
                continue
            errors: list[Exception] = []
            args = _arguments(message, localization)
            # Babel quantizes the whole result. Allow the requested fraction,
            # two digits of percent scaling and a possible rounding carry.
            with localcontext(_NUMBER_CONTEXT) as context:
                for value in args.values():
                    if isinstance(value, int | float | Decimal):
                        context.prec = max(context.prec, Decimal(str(value)).adjusted() + MAX_FRACTION_DIGITS + 4)
                output = function(args, errors)
            if not errors:
                parts = output.parts if isinstance(output, _SafeText) else (output,)
                if not message.markdown:
                    nodes = tuple(tree.literal(part) if isinstance(part, str) else part for part in parts)
                else:
                    nodes = parsing.parse(parts)
                return text._Document(nodes)
        except CatalogError, TypeError, ValueError, ArithmeticError:
            pass
        if not fallback:
            _warn_translation(key, candidate)
    msg = f"Cannot resolve source Fluent message {key}"
    raise ResolutionError(msg)
