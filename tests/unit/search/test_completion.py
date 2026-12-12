"""Analyze completion positions in both valid queries and unfinished input.

Unclosed quotes, ranges, and empty field values can be useful completion contexts
even when the search parser rejects the whole query.
"""

import pytest

from squid.core.search.application.completion import (
    CompletionKind,
    analyze,
    render_value,
)
from squid.core.search.application.parser import SearchQueryParser
from squid.core.search.domain import FieldExpression


def test_a_bare_word_completes_as_a_term() -> None:
    context = analyze("seam")
    assert context.kind is CompletionKind.TERM
    assert context.prefix == "seam"
    assert (context.start, context.end) == (0, 4)


def test_a_field_operator_switches_to_completing_its_value() -> None:
    context = analyze("restriction:sea")
    assert context.kind is CompletionKind.FIELD_VALUE
    assert context.field is not None
    assert context.field.name == "restriction"
    assert context.prefix == "sea"
    # Only the value is replaced, so the field name the user typed survives.
    assert (context.start, context.end) == (12, 15)


def test_only_the_token_under_the_caret_is_completed() -> None:
    context = analyze("kind:door restriction:sea")
    assert context.field is not None
    assert context.field.name == "restriction"
    assert (context.start, context.end) == (22, 25)


def test_an_open_quote_keeps_a_space_inside_the_value() -> None:
    """A name being typed is one value; the space in it does not end the token."""
    context = analyze('creator:"Nu Ha')
    assert context.kind is CompletionKind.FIELD_VALUE
    assert context.prefix == "Nu Ha"
    assert context.quoted is True


@pytest.mark.parametrize(
    ("field", "value", "normalized"),
    [
        ("restriction", "Full Lamp", 'restriction:"Full Lamp"'),
        ("title", 'a "b" \\ c', 'title:"a \\"b\\" \\\\ c"'),
    ],
)
def test_a_rendered_value_round_trips_without_changing_the_chosen_value(
    field: str, value: str, normalized: str
) -> None:
    """Quoting and escaping preserve the chosen value in the parsed expression."""
    query = f"{field}:{render_value(value, quoted=False)}"
    parsed = SearchQueryParser().parse(query)

    assert isinstance(parsed.expression, FieldExpression)
    assert parsed.expression.value == value
    assert parsed.normalized == normalized
