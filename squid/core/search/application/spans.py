"""Read a search as a question about door records that cover many sizes."""

import operator
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Self

from squid.core.builds.domain.openings import Opening
from squid.core.search.domain import (
    BooleanExpression,
    BooleanOperator,
    ComparisonOperator,
    FieldExpression,
    QueryExpression,
    SearchQuery,
    TextExpression,
)
from squid.core.search.domain.query import combine_clauses, has_holder_clauses, typed_comparisons
from squid.core.search.domain.text import normalize_text

_SIZE = re.compile(
    r"(?<!\w)(\d{1,9})\s*[x*\N{MULTIPLICATION SIGN}]\s*(\d{1,9})(?:\s*[x*\N{MULTIPLICATION SIGN}]\s*(\d{1,9}))?(?!\w)",
    re.IGNORECASE,
)
_AXES = ("door_width", "door_height", "door_depth")
_COMPARISONS: dict[ComparisonOperator, Callable[[Any, Any], bool]] = {
    ComparisonOperator.EQUAL: operator.eq,
    ComparisonOperator.LESS_THAN: operator.lt,
    ComparisonOperator.LESS_THAN_OR_EQUAL: operator.le,
    ComparisonOperator.GREATER_THAN: operator.gt,
    ComparisonOperator.GREATER_THAN_OR_EQUAL: operator.ge,
}


@dataclass(frozen=True, slots=True)
class SpanQuery:
    """A search split into what a multi-size record's document answers and what its ranges answer.

    A document says "3 high", not "5x3", so a size becomes `opening` and leaves `query`. Volume
    limits compare the winner at that size.
    """

    query: SearchQuery
    opening: Opening | None = None
    volumes: tuple[FieldExpression, ...] = ()
    creators: frozenset[str] = frozenset()
    """Normalized names or account IDs, one of which a range's winner should credit."""

    @classmethod
    def from_query(cls, query: SearchQuery) -> Self | None:
        """Split a search, or return None when multi-size records can't answer it.

        That is a search for nothing in particular, for two sizes at once, for a volume without a
        size, since every expandable door is small at some size, or for another measurement.
        """
        expression = query.expression
        if expression is None:
            return None
        clauses = (
            expression.operands
            if isinstance(expression, BooleanExpression) and expression.operator is BooleanOperator.AND
            else (expression,)
        )
        sizes: set[Opening] = set()
        axes: dict[str, int] = {}
        kept: list[QueryExpression] = []
        axis_clauses: list[QueryExpression] = []
        volumes: list[FieldExpression] = []
        creators: set[str] = set()
        for clause in clauses:
            match clause:
                case TextExpression(value=value) if found := _SIZE.findall(value):
                    sizes.update((int(width), int(height), int(depth or 1)) for width, height, depth in found)
                    if rest := " ".join(_SIZE.sub(" ", value).split()):
                        kept.append(replace(clause, value=rest))
                case FieldExpression(operator=ComparisonOperator.EQUAL, value=Decimal() | int() as size) if (
                    clause.field.name in _AXES and size == int(size)
                ):
                    if axes.setdefault(clause.field.name, int(size)) != size:
                        return None
                    axis_clauses.append(clause)
                case FieldExpression() if clause.field.name == "volume":
                    volumes.append(clause)
                case _:
                    if isinstance(clause, FieldExpression) and clause.field.name == "creator":
                        creators.add(normalize_text(str(clause.value)))
                    kept.append(clause)
        if {"door_width", "door_height"} <= axes.keys():
            sizes.add((axes["door_width"], axes["door_height"], axes.get("door_depth", 1)))
        else:
            # One side alone names the records that keep it fixed.
            kept.extend(axis_clauses)
        rest = replace(query, expression=combine_clauses(BooleanOperator.AND, *kept))
        if len(sizes) > 1 or (volumes and not sizes) or has_holder_clauses(rest):
            return None
        return cls(rest, next(iter(sizes), None), tuple(volumes), frozenset(creators))

    def accepts(self, volume: int | None) -> bool:
        """Whether the winner's volume at `opening` is within every limit; an unknown one is not."""
        return not self.volumes or (
            volume is not None
            and all(
                _COMPARISONS[comparison](volume, limit)
                for clause in self.volumes
                for comparison, limit in typed_comparisons(clause.operator, clause.value, clause.field.value_type)
            )
        )
