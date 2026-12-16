"""Search query parser tests."""

from decimal import Decimal

import pytest

from squid.core.search.application import (
    DEFAULT_FIELD_REGISTRY,
    FieldDefinition,
    FieldRegistry,
    FieldType,
    QuerySyntaxError,
    SearchQueryParser,
)
from squid.core.search.domain import (
    BooleanExpression,
    BooleanOperator,
    ComparisonOperator,
    FieldExpression,
    NotExpression,
    PresenceExpression,
    RangeValue,
    SearchScope,
    TextExpression,
)


def _field(name: str) -> FieldDefinition:
    field = DEFAULT_FIELD_REGISTRY.resolve(name)
    assert field is not None
    return field


def test_parser_applies_and_before_or_and_supports_implicit_and() -> None:
    parsed = SearchQueryParser().parse('compact OR title:"seamless door" status:approved')

    assert parsed.expression == BooleanExpression(
        BooleanOperator.OR,
        (
            TextExpression("compact"),
            BooleanExpression(
                BooleanOperator.AND,
                (
                    FieldExpression(_field("title"), ComparisonOperator.EQUAL, "seamless door", phrase=True),
                    FieldExpression(_field("status"), ComparisonOperator.EQUAL, "approved"),
                ),
            ),
        ),
    )
    assert parsed.normalized == 'compact OR (title:"seamless door" AND status:approved)'


def test_parser_supports_not_comparisons_and_typed_ranges() -> None:
    parsed = SearchQueryParser().parse("NOT kind:metadata volume:[10 TO 20] opening_time<1.5")

    assert parsed.expression == BooleanExpression(
        BooleanOperator.AND,
        (
            NotExpression(FieldExpression(_field("kind"), ComparisonOperator.EQUAL, "metadata")),
            FieldExpression(_field("volume"), ComparisonOperator.EQUAL, RangeValue(10, 20)),
            FieldExpression(_field("opening_time"), ComparisonOperator.LESS_THAN, 1.5),
        ),
    )


@pytest.mark.parametrize(
    ("field", "written", "operator", "value", "rewritten"),
    [
        ("volume", "12", ComparisonOperator.EQUAL, Decimal(12), "12"),
        ("volume", "<= 12", ComparisonOperator.LESS_THAN_OR_EQUAL, Decimal(12), "<=12"),
        ("volume", "3-7", ComparisonOperator.EQUAL, RangeValue(Decimal(3), Decimal(7)), "3..7"),
        ("volume", "3 TO 7", ComparisonOperator.EQUAL, RangeValue(Decimal(3), Decimal(7)), "3..7"),
        ("created_at", "2026-01-01..2026-02-01", ComparisonOperator.EQUAL, None, None),
        ("title", "<3 door", ComparisonOperator.EQUAL, "<3 door", "<3 door"),
    ],
)
def test_field_comparisons_read_and_write_typed_values(
    field: str,
    written: str,
    operator: ComparisonOperator,
    value: object,
    rewritten: str | None,
) -> None:
    comparison = FieldRegistry.comparison(_field(field), written)

    assert comparison.operator is operator
    if value is None:
        assert isinstance(comparison.value, RangeValue)
    else:
        assert comparison.value == value
    if rewritten is not None:
        assert FieldRegistry.written(comparison) == rewritten
        assert FieldRegistry.comparison(_field(field), rewritten) == comparison


def test_parser_supports_parentheses_and_escaped_phrases() -> None:
    parsed = SearchQueryParser().parse('(tag:slim OR tag:"no observer") NOT "Bob\'s \\"door\\""')

    assert isinstance(parsed.expression, BooleanExpression)
    assert parsed.normalized == '(tag:slim OR tag:"no observer") AND NOT "Bob\'s \\"door\\""'


@pytest.mark.parametrize("query", ["title:*door", "door~2", "title:door^4", "title:do?r"])
def test_parser_rejects_unsupported_lucene_modifiers(query: str) -> None:
    with pytest.raises(QuerySyntaxError, match="unsupported query modifier"):
        SearchQueryParser().parse(query)


def test_lenient_parser_reads_rejected_queries_as_words() -> None:
    parser = SearchQueryParser(lenient=True)

    assert parser.parse("width:3 door").normalized == "width:3 AND door"
    assert parser.parse("nope:3 (door OR").normalized == 'nope AND 3 AND door AND "OR"'


def test_parser_normalizes_alias_and_timestamp() -> None:
    parsed = SearchQueryParser().parse("completion_date>=2026-07-30")

    assert parsed.expression == FieldExpression(
        _field("completion_at"),
        ComparisonOperator.GREATER_THAN_OR_EQUAL,
        "2026-07-30T00:00:00",
    )
    assert parsed.normalized == "completion_at>=2026-07-30T00:00:00"


def test_parser_coerces_units_for_database_defined_data_tag() -> None:
    closing_delay = FieldDefinition(
        "closing_delay",
        FieldType.NUMBER,
        supports_range=True,
        storage_name="tag:42",
        unit_scales=(("s", Decimal("20")), ("gt", Decimal("1"))),
        numeric_step=Decimal("1"),
    )

    parsed = SearchQueryParser(FieldRegistry((closing_delay,))).parse("closing_delay:[0.4s TO 10gt]")

    assert parsed.expression == FieldExpression(
        closing_delay, ComparisonOperator.EQUAL, RangeValue(Decimal("8.0"), Decimal("10"))
    )


def test_record_prefix_preserves_boolean_precedence_and_error_positions() -> None:
    parser = SearchQueryParser()

    assert (
        parser.parse("fastest door OR extender").expression
        == parser.parse("criterion:fastest door OR extender").expression
    )
    with pytest.raises(QuerySyntaxError) as captured:
        parser.parse("fastest smallest AND")
    assert captured.value.position == len("fastest smallest AND")


@pytest.mark.parametrize("scope", [SearchScope.BUILDS, SearchScope.RECORDS])
def test_presence_normalizes_and_round_trips(scope: SearchScope) -> None:
    parser = SearchQueryParser(scope=scope)
    field = parser.registry.resolve("volume")
    assert field is not None
    parsed = parser.parse("VOLUME is not SET OR NOT volume Is Set")
    assert parsed.normalized == "volume IS NOT SET OR NOT volume IS SET"
    assert parsed.expression == BooleanExpression(
        BooleanOperator.OR,
        (PresenceExpression(field, is_set=False), NotExpression(PresenceExpression(field, is_set=True))),
    )
    assert parser.parse(parsed.normalized) == parsed


@pytest.mark.parametrize(
    ("source", "expanded"),
    [
        ('width<=5 tag:AnY(slim, "no, observer")', 'width<=5 AND (tag:slim OR tag:"no, observer")'),
        ("NOT tag:ALL(slim,seamless)", "NOT (tag:slim AND tag:seamless)"),
        ("width:any(05)", "width:5"),
        ("tag:any (door)", "tag:any AND door"),
    ],
)
def test_value_lists_expand_to_boolean_groups(source: str, expanded: str) -> None:
    parser = SearchQueryParser()
    assert parser.parse(source) == parser.parse(expanded)


def test_unit_conversion_overflow_is_a_query_error() -> None:
    with pytest.raises(QuerySyntaxError, match="expects a number"):
        SearchQueryParser().parse("opening_time:1e999999s")
