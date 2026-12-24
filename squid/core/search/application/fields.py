"""Allowlisted search field definitions and value coercion."""

import re
from collections.abc import Iterable
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal, DecimalException
from difflib import get_close_matches
from enum import StrEnum

from squid.core.builds.domain.timing import TIMING_FIELDS
from squid.core.errors import InvalidStateError, ValidationError
from squid.core.i18n import tr
from squid.core.records.domain.models import BuildKind, RecordCriterion, RecordVersionShortcut
from squid.core.search.domain.fields import FieldDefinition, FieldGroup, FieldType, FreeTextWeight, TextMatch
from squid.core.search.domain.query import (
    ACCOUNT_ID_STORAGE,
    ComparisonOperator,
    FieldExpression,
    RangeValue,
    ScalarValue,
    typed_comparisons,
)
from squid.core.search.domain.scope import CATALOGUE_SCOPES, SearchScope
from squid.core.tags.domain.values import MAX_EXPONENT
from squid_i18n import Text, md_tr, plain


class BuildSearchStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class RecordState(StrEnum):
    """Whether a record has competitors. Retired records only appear when a query asks for them."""

    CURRENT = "current"
    RETIRED = "retired"


class SearchBuildKind(StrEnum):
    DOOR = BuildKind.DOOR.value
    ENTRANCE = BuildKind.ENTRANCE.value
    EXTENDER = BuildKind.EXTENDER.value
    UTILITY = BuildKind.UTILITY.value
    OTHER = "other"


class FieldRegistry:
    """Define the field names, aliases, and value types accepted in search queries.

    Built-in fields cover properties such as width and status. Approved data tags
    can add fields with a public query name and a stable storage key such as tag:42.
    The parser uses this registry to resolve names and convert values; the backend
    uses the resulting field definitions for filtering and explicit sorting.
    """

    def __init__(self, fields: Iterable[FieldDefinition]) -> None:
        self._all = tuple(fields)
        self._fields: dict[str, FieldDefinition] = {}
        self._stored: dict[str, FieldDefinition] = {}
        for field in self._all:
            self._stored.setdefault(field.storage, field)
            if not field.queryable:
                continue
            for name in (field.name, *field.aliases):
                key = name.casefold()
                if key in self._fields:
                    raise InvalidStateError(
                        md_tr(
                            t"search-duplicate-search-field = duplicate search field or alias: {name}",
                        )
                    )
                self._fields[key] = field

    def resolve(self, name: str, *, scope: SearchScope = SearchScope.ALL) -> FieldDefinition | None:
        """Resolve a field name or alias without regard to case; return None if unknown."""
        field = self._fields.get(name.casefold())
        if field is None or not field.applies_to(scope):
            return None
        if scope in field.unranked_scopes:
            field = replace(field, ranked=False)
        for enum_scope, value_enum in field.scoped_enums:
            if enum_scope is scope:
                return replace(
                    field,
                    scopes=field.scopes
                    if all(enum is value_enum for _, enum in field.scoped_enums)
                    else frozenset({scope}),
                    value_enum=value_enum,
                    scoped_enums=(),
                )
        return field

    def display_name(self, name: str) -> Text:
        """Label a field by name, alias or storage key, falling back to the name itself."""
        field = self._fields.get(name.casefold()) or self._stored.get(name)
        return field.display_name if field is not None else plain(name.replace("_", " ").capitalize())

    def sort_label(self, sort: str) -> Text:
        """Describe a `field` or `-field` sort, such as "Submitted, newest first"; empty is the default order."""
        if not sort:
            return tr(t"search-sort-default = Default order")
        descending = sort.startswith("-")
        name = sort.removeprefix("-")
        field = self.display_name(name)
        definition = self.resolve(name)
        if definition is not None and definition.value_type is FieldType.TIMESTAMP:
            if descending:
                return tr(t"search-sort-newest = {field}, newest first")
            return tr(t"search-sort-oldest = {field}, oldest first")
        if descending:
            return tr(t"search-sort-descending = {field}, largest first")
        return tr(t"search-sort-ascending = {field}, smallest first")

    @property
    def free_text_fields(self) -> tuple[str, ...]:
        """Include indexed fields such as holder titles that have no query syntax."""
        return tuple(key for key, field in self._stored.items() if field.free_text is not None)

    def stored(self, storage: str) -> FieldDefinition | None:
        """Find the field whose values are indexed under `storage`, queryable or not."""
        return self._stored.get(storage)

    def for_scope(self, scope: SearchScope) -> FieldRegistry:
        """Return the field names and value definitions accepted in this search."""
        if scope not in CATALOGUE_SCOPES:
            return self
        return FieldRegistry(
            (
                *(
                    resolved
                    for field in self.definitions
                    if (resolved := self.resolve(field.name, scope=scope)) is not None
                ),
                *(field for field in self._all if not field.queryable),
            )
        )

    def extended(self, fields: Iterable[FieldDefinition]) -> FieldRegistry:
        """Return a registry with these fields added, keeping the indexed-only ones."""
        return FieldRegistry((*self._all, *fields))

    def suggestions(self, name: str, *, limit: int = 3) -> tuple[str, ...]:
        """Suggest canonical public names for a misspelled field."""
        matches = get_close_matches(name.casefold(), self._fields, n=limit, cutoff=0.55)
        return tuple(dict.fromkeys(self._fields[match].name for match in matches))

    @staticmethod
    def coerce(field: FieldDefinition, raw: str, *, scope: SearchScope = SearchScope.ALL) -> ScalarValue:
        """Convert a literal to the field's value type.

        Numbers accept the field's unit suffixes and must be finite and aligned
        to its numeric step. Dates and timestamps return normalized ISO strings. Booleans
        accept true/false, yes/no, and 1/0 without regard to case.

        Raises:
            ValidationError: If the value does not meet the field's requirements.
        """
        if field.value_enum is not None:
            value = raw.casefold()
            if field.value_enum is BuildSearchStatus:
                value = {"confirmed": "approved", "denied": "rejected"}.get(value, value)
            if value not in field.value_enum or not field.applies_to(scope, value):
                choices = ", ".join(member.value for member in field.value_enum if field.applies_to(scope, member))
                field_name = field.name
                raise ValidationError(md_tr(t"search-field-expects-choice = {field_name} expects one of {choices}."))
            return field.value_enum(value)
        if field.value_type is FieldType.TEXT:
            return raw
        if field.value_type is FieldType.NUMBER:
            try:
                number = _coerce_decimal(raw, field)
            except ValidationError:
                # Already says what is wrong; it is a ValueError too.
                raise
            except (DecimalException, ValueError) as error:
                field_name = field.name
                raise ValidationError(md_tr(t"search-expects-number = {field_name} expects a number")) from error
            return number
        if field.value_type is FieldType.TIMESTAMP:
            try:
                # An offset can move a date outside the years an instant covers.
                typed_comparisons(ComparisonOperator.EQUAL, raw, field.value_type)
                try:
                    return date.fromisoformat(raw).isoformat()
                except ValueError:
                    return datetime.fromisoformat(raw).isoformat()
            except ValueError as error:
                field_name = field.name
                raise ValidationError(
                    md_tr(
                        t"search-expects-iso-date = {field_name} expects an ISO-8601 date or timestamp",
                    )
                ) from error
        lowered = raw.casefold()
        if lowered in {"true", "yes", "1"}:
            return True
        if lowered in {"false", "no", "0"}:
            return False
        field_name = field.name
        raise ValidationError(md_tr(t"search-expects-boolean = {field_name} expects a boolean"))

    @staticmethod
    def comparison(field: FieldDefinition, written: str, *, scope: SearchScope = SearchScope.ALL) -> FieldExpression:
        """Read a value typed for one field, such as `5`, `<=5`, `3..7` or `3 to 7`.

        Comparisons and ranges need a field that supports ranges. Other fields take
        the text as written, so a title can contain `<`. Number fields also accept `3-7`.

        Raises:
            ValidationError: If a value does not meet the field's requirements.
        """
        text = written.strip()
        if field.supports_range:
            for operator, symbol in _WRITTEN_OPERATORS.items():
                if symbol and text.startswith(symbol):
                    value = FieldRegistry.coerce(field, text.removeprefix(symbol).strip(), scope=scope)
                    return FieldExpression(field, operator, value)
            separator = _NUMBER_RANGE if field.value_type is FieldType.NUMBER else _RANGE
            if len(bounds := separator.split(text, maxsplit=1)) == 2:
                lower, upper = (FieldRegistry.coerce(field, bound, scope=scope) for bound in bounds)
                return FieldExpression(field, ComparisonOperator.EQUAL, RangeValue(lower, upper))
        value = FieldRegistry.coerce(
            field, text.removeprefix("=").strip() if field.supports_range else text, scope=scope
        )
        return FieldExpression(field, ComparisonOperator.EQUAL, value, phrase=isinstance(value, str))

    @staticmethod
    def written(expression: FieldExpression) -> str:
        """Write a comparison the way `comparison` reads it."""
        value = expression.value
        if isinstance(value, RangeValue):
            return f"{_written_scalar(value.lower)}..{_written_scalar(value.upper)}"
        return _WRITTEN_OPERATORS[expression.operator] + _written_scalar(value)

    @property
    def names(self) -> tuple[str, ...]:
        """Return canonical registered names."""
        return tuple(dict.fromkeys(field.name for field in self._fields.values()))

    @property
    def definitions(self) -> tuple[FieldDefinition, ...]:
        """Return canonical field definitions without alias duplicates."""
        return tuple(dict.fromkeys(self._fields.values()))


# Two-character symbols come first, so `<=5` is not read as `<` and `=5`.
_WRITTEN_OPERATORS = {
    ComparisonOperator.LESS_THAN_OR_EQUAL: "<=",
    ComparisonOperator.GREATER_THAN_OR_EQUAL: ">=",
    ComparisonOperator.LESS_THAN: "<",
    ComparisonOperator.GREATER_THAN: ">",
    ComparisonOperator.EQUAL: "",
}
_RANGE = re.compile(r"\s*\.\.\s*|\s+to\s+", re.IGNORECASE)
# A hyphen after a value separates bounds; a leading one stays a minus sign. Dates keep
# their hyphens because only number fields use this.
_NUMBER_RANGE = re.compile(r"\s*\.\.\s*|\s+to\s+|(?<=[^\s-])\s*-\s*", re.IGNORECASE)


def _written_scalar(value: ScalarValue) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


_GAME_TICK_UNITS = (("gt", Decimal(1)), ("rt", Decimal(2)), ("s", Decimal(20)))


def _timing(name: str, *, sortable: bool = False) -> FieldDefinition:
    return FieldDefinition(
        name,
        FieldType.NUMBER,
        supports_range=True,
        scopes=CATALOGUE_SCOPES,
        holder_scoped=True,
        supports_sort=sortable,
        unit_scales=_GAME_TICK_UNITS,
        unit="gt",
        group=FieldGroup.TIMING,
        examples=(f"{name}<20", f"{name}:[1s TO 2s]"),
    )


def _dimension(name: str, *, scopes: frozenset[SearchScope]) -> FieldDefinition:
    return FieldDefinition(
        name,
        FieldType.NUMBER,
        supports_range=True,
        supports_sort=True,
        scopes=scopes,
        group=FieldGroup.SIZE,
        examples=(f"{name}:3", f"{name}<=5"),
    )


_WORDS = TextMatch.WORDS
_RECORDS = frozenset({SearchScope.RECORDS})
_BUILDS = frozenset({SearchScope.BUILDS})

DEFAULT_FIELD_REGISTRY = FieldRegistry(
    (
        FieldDefinition(
            "title",
            FieldType.TEXT,
            ranked=True,
            supports_sort=True,
            scopes=CATALOGUE_SCOPES,
            text_match=_WORDS,
            free_text=FreeTextWeight.A,
            examples=("title:piston", 'title:"flush door"'),
        ),
        FieldDefinition(
            "name",
            FieldType.TEXT,
            ranked=True,
            text_match=_WORDS,
            free_text=FreeTextWeight.A,
            examples=("name:cobble",),
        ),
        FieldDefinition(
            "subtitle",
            FieldType.TEXT,
            ranked=True,
            scopes=CATALOGUE_SCOPES,
            text_match=_WORDS,
            free_text=FreeTextWeight.B,
            examples=("subtitle:seamless",),
        ),
        FieldDefinition(
            "description",
            FieldType.TEXT,
            ranked=True,
            text_match=_WORDS,
            free_text=FreeTextWeight.D,
            examples=("description:tileable",),
        ),
        FieldDefinition(
            "tag",
            FieldType.TEXT,
            multi_valued=True,
            ranked=True,
            free_text=FreeTextWeight.B,
            group=FieldGroup.CLASSIFICATION,
            examples=("tag:tileable",),
        ),
        FieldDefinition(
            "restriction",
            FieldType.TEXT,
            multi_valued=True,
            ranked=True,
            scopes=CATALOGUE_SCOPES,
            unranked_scopes=_RECORDS,
            free_text=FreeTextWeight.B,
            group=FieldGroup.CLASSIFICATION,
            examples=("restriction:observerless", "NOT restriction:slimeless"),
        ),
        FieldDefinition(
            "type",
            FieldType.TEXT,
            multi_valued=True,
            ranked=True,
            scopes=CATALOGUE_SCOPES,
            unranked_scopes=_RECORDS,
            free_text=FreeTextWeight.B,
            group=FieldGroup.CLASSIFICATION,
            examples=("type:flush",),
        ),
        FieldDefinition(
            "pattern",
            FieldType.TEXT,
            multi_valued=True,
            ranked=True,
            free_text=FreeTextWeight.B,
            group=FieldGroup.CLASSIFICATION,
            examples=("pattern:regular",),
        ),
        FieldDefinition(
            "creator",
            FieldType.TEXT,
            multi_valued=True,
            ranked=True,
            scopes=CATALOGUE_SCOPES,
            free_text=FreeTextWeight.C,
            group=FieldGroup.CREDIT,
            examples=("creator:Steve",),
        ),
        FieldDefinition(ACCOUNT_ID_STORAGE, FieldType.TEXT, queryable=False),
        FieldDefinition(
            "version",
            FieldType.TEXT,
            multi_valued=True,
            free_text=FreeTextWeight.D,
            group=FieldGroup.CLASSIFICATION,
            examples=("version:1.21",),
        ),
        FieldDefinition(
            "status",
            FieldType.TEXT,
            scopes=_BUILDS,
            scoped_enums=((SearchScope.BUILDS, BuildSearchStatus),),
            group=FieldGroup.CLASSIFICATION,
            examples=("status:approved",),
            vocabulary="build_status",
        ),
        FieldDefinition(
            "kind",
            FieldType.TEXT,
            scopes=CATALOGUE_SCOPES,
            scoped_enums=((SearchScope.BUILDS, SearchBuildKind), (SearchScope.RECORDS, SearchBuildKind)),
            value_scopes=((SearchBuildKind.OTHER, SearchScope.BUILDS),),
            group=FieldGroup.CLASSIFICATION,
            examples=("kind:door",),
            vocabulary="search_build_kind",
        ),
        FieldDefinition(
            "criterion",
            FieldType.TEXT,
            aliases=("base_title",),
            storage_name="base_title",
            scopes=_RECORDS,
            value_enum=RecordCriterion,
            free_text=FreeTextWeight.B,
            group=FieldGroup.RECORD,
            examples=("criterion:fastest", "fastest 2x2 door"),
            vocabulary="record_criterion",
        ),
        FieldDefinition(
            "version_scope",
            FieldType.TEXT,
            scopes=_RECORDS,
            value_enum=RecordVersionShortcut,
            group=FieldGroup.RECORD,
            examples=("version_scope:up_to_date",),
            vocabulary="version_scope",
        ),
        FieldDefinition(
            "record_version",
            FieldType.TEXT,
            suggested_values=("all_time", "up_to_date"),
            scopes=_RECORDS,
            group=FieldGroup.RECORD,
            examples=("record_version:up_to_date",),
            vocabulary="version_scope",
        ),
        FieldDefinition(
            "record_state",
            FieldType.TEXT,
            scopes=_RECORDS,
            value_enum=RecordState,
            group=FieldGroup.RECORD,
            examples=("record_state:retired",),
            vocabulary="record_state",
        ),
        # Holders are matched by build ID; their titles and credits only answer bare text,
        # and rank below the record's own category text.
        FieldDefinition("holder", FieldType.TEXT, queryable=False),
        FieldDefinition("holder_title", FieldType.TEXT, queryable=False, free_text=FreeTextWeight.D),
        FieldDefinition("holder_creator", FieldType.TEXT, queryable=False, free_text=FreeTextWeight.D),
        FieldDefinition(
            "former_holder",
            FieldType.NUMBER,
            scopes=_RECORDS,
            group=FieldGroup.RECORD,
            examples=("former_holder:42",),
        ),
        FieldDefinition(
            "tied",
            FieldType.NUMBER,
            scopes=_RECORDS,
            group=FieldGroup.RECORD,
            examples=("tied:42",),
        ),
        FieldDefinition("category_tag_id", FieldType.NUMBER, queryable=False),
        FieldDefinition(
            "volume",
            FieldType.NUMBER,
            supports_range=True,
            supports_sort=True,
            scopes=CATALOGUE_SCOPES,
            holder_scoped=True,
            group=FieldGroup.SIZE,
            examples=("volume<1000",),
        ),
        *(_dimension(name, scopes=_BUILDS) for name in ("width", "height", "depth")),
        *(_dimension(name, scopes=CATALOGUE_SCOPES) for name in ("door_width", "door_height", "door_depth")),
        FieldDefinition(
            "orientation",
            FieldType.TEXT,
            scopes=CATALOGUE_SCOPES,
            group=FieldGroup.CLASSIFICATION,
            examples=("orientation:trapdoor",),
        ),
        FieldDefinition(
            "extender_length",
            FieldType.NUMBER,
            supports_range=True,
            scopes=CATALOGUE_SCOPES,
            group=FieldGroup.SIZE,
            examples=("extender_length>=10",),
        ),
        FieldDefinition(
            "completion_at",
            FieldType.TIMESTAMP,
            supports_range=True,
            aliases=("completion_date",),
            group=FieldGroup.DATE,
            examples=("completion_at>=2024-01-01",),
        ),
        FieldDefinition(
            "created_at",
            FieldType.TIMESTAMP,
            supports_range=True,
            supports_sort=True,
            group=FieldGroup.DATE,
            examples=("created_at:[2025-01-01 TO 2025-06-30]",),
        ),
        FieldDefinition(
            "updated_at",
            FieldType.TIMESTAMP,
            supports_range=True,
            supports_sort=True,
            group=FieldGroup.DATE,
            examples=("updated_at>=2025-01-01",),
        ),
        *(_timing(name, sortable=name == "opening_time") for name in TIMING_FIELDS.values()),
    )
)


def _coerce_decimal(raw: str, field: FieldDefinition) -> Decimal:
    normalized = raw.strip().casefold()
    if not field.unit_scales:
        value = Decimal(normalized)
    else:
        matches = sorted(field.unit_scales, key=lambda item: len(item[0]), reverse=True)
        for suffix, scale in matches:
            if normalized.endswith(suffix.casefold()):
                number = normalized[: -len(suffix)].strip()
                value = Decimal(number) * scale
                break
        else:
            value = Decimal(normalized)
    if not value.is_finite():
        msg = tr(t"search-search-numbers-finite = Search numbers must be finite")
        raise ValidationError(msg)
    if abs(value.adjusted()) > MAX_EXPONENT:
        raise ValueError(raw)
    if field.numeric_step is not None and value % field.numeric_step != 0:
        field_name = field.name
        step = str(field.numeric_step)
        raise ValidationError(md_tr(t"search-align-increments = {field_name} must align to increments of {step}"))
    return value
