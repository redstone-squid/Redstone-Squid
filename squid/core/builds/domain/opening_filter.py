"""Door opening filters written as short expressions, such as `3x3`, `3+x3+` or `nx(n+1), n>=3`."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from math import ceil, floor
from typing import Literal, Self

from squid.core.builds.domain.expansion_math import (
    Comparison,
    ComparisonOperator,
    ExpressionError,
    ExpressionParser,
    Junction,
    Polynomial,
)
from squid.core.builds.domain.openings import Opening, OpeningCondition, OpeningGrid, OpeningStep
from squid.core.errors import ErrorCode, ValidationError
from squid.core.validation import FieldErrorCode, SimpleIssue

MAX_EXPRESSION_LENGTH = 128
MAX_NUMBER = 999_999_999
"""The largest number in an expression, which keeps every size it describes within a 64-bit integer."""

_SPELLINGS = str.maketrans(
    {
        "\N{MULTIPLICATION SIGN}": "x",
        "\N{MINUS SIGN}": "-",
        "\N{EN DASH}": "-",
        "\N{EM DASH}": "-",
        "\N{GREATER-THAN OR EQUAL TO}": ">=",
        "\N{LESS-THAN OR EQUAL TO}": "<=",
    }
)
_VARIABLE = re.compile(r"[a-wyz]")
_EXACT = re.compile(r"[1-9]\d{0,8}")
_RANGE = re.compile(r"([1-9]\d{0,8})-([1-9]\d{0,8})")
_AT_LEAST = re.compile(r"([1-9]\d{0,8})\+")

_NUMBER_TOO_LARGE = f"Use numbers up to {MAX_NUMBER:,}."


class OpeningShape(StrEnum):
    """How a door opening's width compares with its height, and the keyword that asks for it."""

    SQUARE = "square"
    WIDE = "wide"
    TALL = "tall"

    @property
    def condition(self) -> OpeningCondition:
        """Width minus height compared with zero."""
        signs: dict[OpeningShape, Literal[-1, 0, 1]] = {
            OpeningShape.SQUARE: 0,
            OpeningShape.WIDE: 1,
            OpeningShape.TALL: -1,
        }
        return OpeningCondition(terms=(((1, 0, 0), 1), ((0, 1, 0), -1)), sign=signs[self])


@dataclass(frozen=True, slots=True)
class _Linear:
    """`coefficient * variable + constant` on one axis."""

    variable: str
    coefficient: int
    constant: int


@dataclass(frozen=True, slots=True)
class DoorOpeningFilter:
    """Door openings to keep, as an `expression` and the openings it describes.

    An expression names a size and any number of comma-separated limits, in any order:

    - A size is a width, a height and an optional depth joined by `x`. Each side is a number
      (`3`), a range (`3-5`), a minimum (`3+`), `any`, or a linear formula in one variable
      such as `n`, `n+1` or `2n+1`. A side left out or `any` matches every value, and a
      missing depth matches any depth, so `3x3` includes 3x3x2.
    - A variable keeps sides in step: `nxn` is every square and `nx(n+1)` every opening one
      taller than wide. Variables are single letters other than `x`. Each runs over every
      value that keeps its sides at least 1 unless a limit such as `n>=3` or `2<=n<=10`
      narrows it.
    - `square`, `wide` and `tall` compare width with height.

    `3+x3+` therefore includes 3x7, while `nxn, n>=3` keeps only squares. An empty expression
    keeps every opening; any other keeps only doors with a known opening. Some doors open the
    same either way round, so callers match those against the flipped opening too.
    """

    expression: str = ""
    grid: OpeningGrid | None = None
    conditions: tuple[OpeningCondition, ...] = ()

    @classmethod
    def parse(cls, expression: str) -> Self:
        """Read `expression`, raising an `INVALID_QUERY` validation error that names the problem."""
        text = " ".join(expression.split())
        if not text:
            return cls()
        if len(text) > MAX_EXPRESSION_LENGTH:
            msg = f"Keep an opening under {MAX_EXPRESSION_LENGTH} characters."
            raise _invalid(msg)
        try:
            grid, conditions = _compile(text.lower().translate(_SPELLINGS))
        except ExpressionError as error:
            raise _invalid(str(error)) from error
        return cls(text, grid, conditions)

    @classmethod
    def parse_one(cls, expression: str) -> Opening:
        """Read an expression that names one opening, such as `5x3` or `5x3x2`, raising the errors `parse` does."""
        opening = cls.parse(expression).chosen
        if opening is None:
            msg = "Name one opening, such as 5x3."
            raise _invalid(msg)
        return opening

    @property
    def is_any(self) -> bool:
        return self.grid is None and not self.conditions

    @property
    def exact(self) -> Opening | None:
        """The one opening kept, when the expression names every side including depth, such as `3x3x1`."""
        return self.grid.origin if self.grid is not None and not self.grid.steps and not self.conditions else None

    @property
    def chosen(self) -> Opening | None:
        """The one opening to measure doors at. A size without a depth, such as `5x3`, means one block deep."""
        if self.grid is None or self.conditions:
            return None
        deeper = self.grid.steps == (OpeningStep(delta=(0, 0, 1), last=None),) and self.grid.origin[2] == 1
        return self.grid.origin if deeper or not self.grid.steps else None

    def contains(self, opening: Opening, *, flippable: bool = False) -> bool:
        """Whether `opening` matches, or with `flippable`, matches with width and height swapped."""
        width, height, depth = opening
        return self._contains(opening) or (flippable and self._contains((height, width, depth)))

    def overlap(self, grid: OpeningGrid) -> OpeningGrid | None:
        """`grid` without openings before or beside the ones that match, or None when none match.

        The result starts at an opening that matches. With `wide` or `tall`, later ones may not.
        """
        found = grid if self.grid is None else grid.intersection(self.grid)
        for condition in self.conditions:
            if found is None:
                return None
            # Every condition is an `OpeningShape`, the sign of width minus height.
            if condition.sign == 0:
                found = found.intersection(_SQUARES)
                continue
            width, height, _ = found.origin
            ahead = condition.sign * (width - height)
            if ahead > 0:
                continue
            # Steps never share a side, so at most one of them moves towards the shape.
            slopes = [condition.sign * (step.delta[0] - step.delta[1]) for step in found.steps]
            index = next((i for i, slope in enumerate(slopes) if slope > 0), None)
            if index is None:
                return None
            needed, last = -ahead // slopes[index] + 1, found.steps[index].last
            found = found.slice(index, needed, last) if last is None or needed <= last else None
        return found if found is not None and self._contains(found.origin) else None

    def _contains(self, opening: Opening) -> bool:
        return (self.grid is None or self.grid.contains(opening)) and all(
            condition.contains(opening) for condition in self.conditions
        )


ANY_DOOR_OPENING = DoorOpeningFilter()

_SQUARES = OpeningGrid(
    origin=(1, 1, 1), steps=(OpeningStep(delta=(1, 1, 0), last=None), OpeningStep(delta=(0, 0, 1), last=None))
)


def _invalid(message: str) -> ValidationError:
    return ValidationError(
        message, code=ErrorCode.INVALID_QUERY, issues=(SimpleIssue(field="opening", code=FieldErrorCode.INVALID_VALUE),)
    )


def _compile(text: str) -> tuple[OpeningGrid | None, tuple[OpeningCondition, ...]]:
    size: list[str] | None = None
    limits: list[str] = []
    shapes: list[OpeningShape] = []
    for part in (part.strip() for part in text.split(",")):
        if part in OpeningShape:
            shapes.append(OpeningShape(part))
        elif re.search(r"[<>=]", part):
            limits.append(part)
        elif size is None and ("x" in part or "*" in part):
            # With an explicit separator, stars multiply within a side, as in 2*n x n.
            separator = "x" if "x" in part else "*"
            size = [side.strip() for side in part.split(separator)]
        else:
            msg = f"Expected a size such as 3x3, a limit such as n>=3, or square, wide or tall, not {part!r}."
            raise ExpressionError(msg)
    if size is not None and len(size) not in (2, 3):
        msg = "Give a width and a height, and optionally a depth: 3x3 or 3x3x2."
        raise ExpressionError(msg)
    sides = [*(size or ()), *[""] * (3 - len(size or ()))]
    formulas = [side for side in sides if side != "any"]
    variables = tuple(dict.fromkeys(_VARIABLE.findall(",".join([*formulas, *limits]))))
    if len(variables) > 3:
        msg = "Use at most three variables."
        raise ExpressionError(msg)
    parser = ExpressionParser(variables)
    axes = [_side(side, parser) for side in sides]
    bounds = _bounds(limits, parser, axes)
    conditions = tuple(dict.fromkeys(shape.condition for shape in shapes))
    if size is None:
        return None, conditions
    return _grid(axes, bounds), conditions


type _Side = int | tuple[int, int | None] | _Linear
"""An exact value, an inclusive range with an optional maximum, or a formula."""


def _side(text: str, parser: ExpressionParser) -> _Side:
    if text in ("", "any"):
        return (1, None)
    if _EXACT.fullmatch(text):
        return int(text)
    if match := _RANGE.fullmatch(text):
        low, high = sorted(int(value) for value in match.groups())
        return (low, high)
    if match := _AT_LEAST.fullmatch(text):
        return (int(match[1]), None)
    polynomial = parser.polynomial(text)
    used = [index for index in range(len(parser.variables)) if any(powers[index] for powers, _ in polynomial.terms)]
    coefficients = dict(polynomial.terms)
    if polynomial.degree > 1 or len(used) != 1:
        msg = f"Write each side with one variable, such as n or 2n+1, not {text!r}."
        raise ExpressionError(msg)
    [index] = used
    unit = tuple(int(i == index) for i in range(len(parser.variables)))
    coefficient = coefficients[unit]
    constant = coefficients.get((0,) * len(parser.variables), Fraction(0))
    if coefficient.denominator != 1 or constant.denominator != 1 or coefficient <= 0:
        msg = f"Write {text!r} with whole numbers and a positive multiple of {parser.variables[index]}."
        raise ExpressionError(msg)
    if max(coefficient, abs(constant)) > MAX_NUMBER:
        raise ExpressionError(_NUMBER_TOO_LARGE)
    return _Linear(parser.variables[index], int(coefficient), int(constant))


def _bounds(limits: list[str], parser: ExpressionParser, axes: list[_Side]) -> dict[str, tuple[int, int | None]]:
    """Each variable's range: the smallest value keeping its sides at least 1, narrowed by `limits`."""
    lows: dict[str, int] = {}
    highs: dict[str, int] = {}
    for axis in axes:
        if isinstance(axis, _Linear):
            low = ceil(Fraction(1 - axis.constant, axis.coefficient))
            lows[axis.variable] = max(low, lows.get(axis.variable, low))
    for limit in limits:
        for variable, low, high in _limits(limit, parser):
            if variable not in lows:
                msg = f"{variable} is limited but no side uses it."
                raise ExpressionError(msg)
            if any(abs(bound) > MAX_NUMBER for bound in (low, high) if bound is not None):
                raise ExpressionError(_NUMBER_TOO_LARGE)
            if low is not None:
                lows[variable] = max(low, lows[variable])
            if high is not None:
                highs[variable] = min(high, highs.get(variable, high))
    for variable, high in highs.items():
        if high < lows[variable]:
            msg = f"No value of {variable} fits its limits."
            raise ExpressionError(msg)
    return {variable: (low, highs.get(variable)) for variable, low in lows.items()}


_MIRRORED: dict[ComparisonOperator, ComparisonOperator] = {
    "lt": "gt",
    "le": "ge",
    "eq": "eq",
    "ne": "ne",
    "ge": "le",
    "gt": "lt",
}


def _limits(text: str, parser: ExpressionParser) -> Iterator[tuple[str, int | None, int | None]]:
    """Each comparison in `text` of a variable with a number, as the variable and its bounds."""
    predicate = parser.predicate(text)
    comparisons = predicate.children if isinstance(predicate, Junction) and predicate.operator == "and" else ()
    if not comparisons:
        comparisons = (predicate,)
    for comparison in comparisons:
        bound = _limit(comparison) if isinstance(comparison, Comparison) else None
        if bound is None:
            msg = f"Write limits such as n>=3 or 2<=n<=10, not {text!r}."
            raise ExpressionError(msg)
        coefficient, variable, operator, value = bound
        name = parser.variables[variable]
        match operator if coefficient > 0 else _MIRRORED[operator]:
            case "eq" if value.denominator == 1:
                yield name, int(value), int(value)
            case "ge":
                yield name, ceil(value), None
            case "gt":
                yield name, floor(value) + 1, None
            case "le":
                yield name, None, floor(value)
            case "lt":
                yield name, None, ceil(value) - 1
            case _:
                msg = f"{name} has no whole value in {text!r}."
                raise ExpressionError(msg)


def _limit(comparison: Comparison) -> tuple[Fraction, int, ComparisonOperator, Fraction] | None:
    """`a·v + b op c` as a, v's index, op and (c - b) / a; None for anything else."""
    formula, number, operator = comparison.left.expression, comparison.right.expression, comparison.operator
    if not isinstance(formula, Polynomial) or not isinstance(number, Polynomial) or operator == "ne":
        return None
    if comparison.left.modulus is not None or comparison.right.modulus is not None:
        return None
    if formula.degree == 0:
        formula, number, operator = number, formula, _MIRRORED[operator]
    zero = (0,) * len(formula.variables)
    terms = dict(formula.terms)
    linear = [powers for powers in terms if sum(powers) == 1]
    if formula.degree != 1 or number.degree != 0 or len(linear) != 1:
        return None
    [powers] = linear
    coefficient = terms[powers]
    return coefficient, powers.index(1), operator, (number.evaluate(zero) - terms.get(zero, Fraction(0))) / coefficient


def _grid(axes: list[_Side], bounds: dict[str, tuple[int, int | None]]) -> OpeningGrid:
    origin = [0, 0, 0]
    steps: list[OpeningStep] = []
    for variable, (low, high) in bounds.items():
        delta = [0, 0, 0]
        for index, axis in enumerate(axes):
            if isinstance(axis, _Linear) and axis.variable == variable:
                origin[index] = axis.constant + axis.coefficient * low
                delta[index] = axis.coefficient
        if high != low:
            steps.append(OpeningStep(delta=(delta[0], delta[1], delta[2]), last=None if high is None else high - low))
    for index, axis in enumerate(axes):
        if isinstance(axis, int):
            origin[index] = axis
        elif isinstance(axis, tuple):
            low, high = axis
            origin[index] = low
            if high != low:
                delta = tuple(int(i == index) for i in range(3))
                steps.append(
                    OpeningStep(delta=(delta[0], delta[1], delta[2]), last=None if high is None else high - low)
                )
    return OpeningGrid(origin=(origin[0], origin[1], origin[2]), steps=tuple(steps))


@dataclass(frozen=True, slots=True)
class OpeningChoice:
    """An opening expression a listing suggests, and how many builds it would keep."""

    expression: str
    builds: int


# Fixed so the website can draw them before it knows which ones have builds; keep in step with
# OPENING_PICKS in web/src/features/catalogue/filters/door-opening.ts.
SUGGESTED_OPENINGS = ("2x2", "3x3", "4x4", "5x5", "6x6", "7x7", "nxn", "nx(n+1)", "wide", "tall")
"""The openings listings suggest, in display order. Each listing offers those it has builds for."""
