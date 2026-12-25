"""Find the part of a query being edited so the UI can offer completions.

Incomplete input such as `restriction:` fails full query parsing but still needs
suggestions. This module examines the text before the caret without validating
the whole query. The result identifies a field value, range, or bare term and
the span that a selected completion should replace.
"""

import re
from dataclasses import dataclass
from enum import StrEnum

from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY, FieldDefinition, FieldRegistry, FieldType
from squid.core.search.application.parser import render_value as render_value

_OPERATOR = re.compile(r":|[<>]=?")

BOOLEAN_KEYWORDS = ("AND", "OR", "NOT")


class CompletionKind(StrEnum):
    """What the caret is positioned to complete."""

    TERM = "term"
    """A bare word: a field name, a boolean keyword, or free search text."""

    FIELD_VALUE = "field_value"
    """The value half of a `field:value` expression."""

    RANGE = "range"
    """Inside a `[low TO high]` range, where only syntax can be suggested."""


@dataclass(frozen=True, slots=True)
class CompletionContext:
    """What the caret sits in, and the span a chosen value replaces."""

    kind: CompletionKind
    prefix: str
    """What has been typed for the token being completed."""

    start: int
    end: int
    """Exclusive end of the replacement span `query[start:end]`."""

    field: FieldDefinition | None = None
    quoted: bool = False
    """Whether the value being completed opened a quote that must be closed."""


def analyze(
    query: str,
    cursor: int | None = None,
    registry: FieldRegistry = DEFAULT_FIELD_REGISTRY,
) -> CompletionContext:
    """Describe the token before `cursor`, defaulting to the end of the query.

    Cursor positions outside the string are clamped to its bounds. The replacement
    span ends at the cursor, so any text after it is left for the caller to handle.
    """
    position = len(query) if cursor is None else max(0, min(cursor, len(query)))
    start = 0
    in_quote = escaped = False
    range_head: str | None = None
    for index, character in enumerate(query[:position]):
        if escaped:
            escaped = False
        elif in_quote and character == "\\":
            escaped = True
        elif character == '"':
            in_quote = not in_quote
        elif not in_quote:
            if character == "[":
                range_head = query[start:index]
            elif character == "]":
                range_head = None
            if character.isspace() or character in "()[]":
                start = index + 1

    if range_head is not None:
        field, _ = _split_field(range_head, registry)
        return CompletionContext(CompletionKind.RANGE, query[start:position], start, position, field)

    token = query[start:position]

    field, operator_end = _split_field(token, registry)
    if field is None:
        return CompletionContext(CompletionKind.TERM, token, start, position)

    value = token[operator_end:]
    quoted = value.startswith('"')
    if quoted:
        value = re.sub(r'\\(["\\])', r"\1", value[1:] if in_quote else value[1:].removesuffix('"'))
    return CompletionContext(
        CompletionKind.FIELD_VALUE,
        value,
        start + operator_end,
        position,
        field,
        quoted=quoted,
    )


def completes_values(field: FieldDefinition) -> bool:
    """Return whether the field supports fixed or indexed text completions."""
    return field.value_type is FieldType.TEXT


def _split_field(token: str, registry: FieldRegistry) -> tuple[FieldDefinition | None, int]:
    """Return the registered field and the offset where its value begins.

    Return `(None, 0)` for bare terms and unknown field names. Unknown names receive
    field-name suggestions rather than value suggestions.
    """
    operator = _OPERATOR.search(token)
    if operator is None:
        return None, 0
    field = registry.resolve(token[: operator.start()])
    return (field, operator.end()) if field is not None else (None, 0)
