"""Analysis helpers shared by search ranking adapters."""

from dataclasses import dataclass
from functools import lru_cache
from math import ceil

from squid.core.search.domain import (
    BooleanExpression,
    BooleanOperator,
    ComparisonOperator,
    FieldExpression,
    NotExpression,
    PresenceExpression,
    QueryExpression,
    SearchQuery,
    TextExpression,
    TextMatch,
)
from squid.core.search.domain.text import TextAnalysis, close_distance, clues, normalize_text

TAG_HIERARCHY_FIELDS = frozenset({"tag", "restriction", "pattern", "type"})


def tag_keywords(query: SearchQuery) -> tuple[tuple[str, str], ...]:
    """Return tag keyword clauses, including those under NOT."""

    def visit(expression: QueryExpression | None) -> set[tuple[str, str]]:
        if isinstance(expression, BooleanExpression):
            return set().union(*(visit(operand) for operand in expression.operands))
        if isinstance(expression, NotExpression):
            return visit(expression.operand)
        if isinstance(expression, FieldExpression) and expression.operator is ComparisonOperator.EQUAL:
            storage, value = expression.stored()
            if (
                storage in TAG_HIERARCHY_FIELDS
                and expression.field.text_match is TextMatch.KEYWORD
                and isinstance(value, str)
            ):
                return {(storage, value)}
        return set()

    return tuple(sorted(visit(query.expression)))


def positive_text_expressions(query: SearchQuery) -> tuple[TextExpression | FieldExpression, ...]:
    """Return text clauses and clauses on ranked fields outside an odd number of NOT operators.

    These clauses supply ranking terms only. Their original AND/OR relationships
    are discarded here; the backend must still apply the complete query to filter
    results. For example, `piston NOT slime` contributes only `piston`.
    """
    expressions: list[TextExpression | FieldExpression] = []
    if query.expression is not None:
        _collect_positive_text(query.expression, expressions, negated=False)
    return tuple(expressions)


def is_filter_only(query: SearchQuery) -> bool:
    """Return whether a query has no positive text that should affect rank."""
    return not positive_text_expressions(query)


def _collect_positive_text(
    expression: QueryExpression,
    output: list[TextExpression | FieldExpression],
    *,
    negated: bool,
) -> None:
    if isinstance(expression, NotExpression):
        _collect_positive_text(expression.operand, output, negated=not negated)
    elif isinstance(expression, BooleanExpression):
        for operand in expression.operands:
            _collect_positive_text(operand, output, negated=negated)
    elif negated:
        return
    elif isinstance(expression, TextExpression) or (isinstance(expression, FieldExpression) and expression.ranked):
        output.append(expression)


def close_match_terms(query: SearchQuery) -> frozenset[str]:
    """Return the unquoted, non-negated query terms that may match close spellings."""
    found: set[str] = set()
    for expression in positive_text_expressions(query):
        if isinstance(expression, FieldExpression) and expression.field.text_match is not TextMatch.WORDS:
            continue
        if expression.phrase:
            continue
        value = expression.value if isinstance(expression, TextExpression) else str(expression.value)
        found.update(term for term in clues(value) if close_distance(term))
    return frozenset(found)


def required_keywords(query: SearchQuery) -> frozenset[tuple[str, str]]:
    """Return exact text filters shared by every branch, keyed like indexed search evidence."""

    def visit(expression: QueryExpression | None) -> frozenset[tuple[str, str]]:
        if isinstance(expression, BooleanExpression):
            branches = [visit(operand) for operand in expression.operands]
            first, *rest = branches
            return first.union(*rest) if expression.operator is BooleanOperator.AND else first.intersection(*rest)
        if isinstance(expression, FieldExpression) and expression.operator is ComparisonOperator.EQUAL:
            storage, value = expression.stored()
            if expression.field.text_match is TextMatch.KEYWORD and isinstance(value, str):
                return frozenset({(storage, normalize_text(value))})
        return frozenset()

    return visit(query.expression)


def mentions_field(query: SearchQuery, name: str) -> bool:
    """Tell whether any clause, including negated ones, names the field."""

    def visit(expression: QueryExpression | None) -> bool:
        match expression:
            case BooleanExpression(operands=operands):
                return any(visit(operand) for operand in operands)
            case NotExpression(operand=operand):
                return visit(operand)
            case FieldExpression(field=field) | PresenceExpression(field=field):
                return field.name == name
            case _:
                return False

    return visit(query.expression)


@dataclass(frozen=True, slots=True)
class TextPlan:
    """One free-text clause. Each clue is a word, protected token or contiguous CJK run."""

    required: frozenset[str]
    optional: frozenset[str]
    minimum: int

    @classmethod
    def from_text(cls, value: str, *, flexible: bool) -> TextPlan:
        words = frozenset(analyze(value).clues)
        if not flexible or not 3 <= len(words) <= 32 or " " not in value:
            return cls(words, frozenset(), 0)
        required = frozenset(word for word in words if any(c.isdigit() for c in word))
        optional = words - required
        # A size alone is insufficient when the query includes descriptive words.
        minimum = max(1, ceil(len(words) * 0.6) - len(required)) if optional else 0
        return cls(required, optional, minimum)

    def satisfied(self, found: set[str]) -> bool:
        return self.required <= found and len(self.optional & found) >= self.minimum


@lru_cache(maxsize=256)
def analyze(value: str) -> TextAnalysis:
    """Reuse the normalized query across documents and repeated labels on a result page."""
    return TextAnalysis.from_value(value)
