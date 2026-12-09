"""Door opening filters written as short expressions, such as `3x3`, `3+x3+` or `nx(n+1), n>=3`."""

import re
from collections.abc import Iterator, Mapping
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

MAX_EXPRESSION_LENGTH = 128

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

    @property
    def is_any(self) -> bool:
        return self.grid is None and not self.conditions

    @property
    def exact(self) -> Opening | None:
        """The one opening kept, when the expression names every side including depth, such as `3x3x1`."""
        return self.grid.origin if self.grid is not None and not self.grid.steps and not self.conditions else None

    def contains(self, opening: Opening, *, flippable: bool = False) -> bool:
        """Whether `opening` matches, or with `flippable`, matches with width and height swapped."""
        width, height, depth = opening
        return self._contains(opening) or (flippable and self._contains((height, width, depth)))

    def _contains(self, opening: Opening) -> bool:
        return (self.grid is None or self.grid.contains(opening)) and all(
            condition.contains(opening) for condition in self.conditions
        )


ANY_DOOR_OPENING = DoorOpeningFilter()


def _invalid(message: str) -> ValidationError:
    return ValidationError(message, code=ErrorCode.INVALID_QUERY)


def _compile(text: str) -> tuple[OpeningGrid | None, tuple[OpeningCondition, ...]]:
    size: list[str] | None = None
    limits: list[str] = []
    shapes: list[OpeningShape] = []
    for part in (part.strip() for part in text.split(",")):
        if part in OpeningShape:
            shapes.append(OpeningShape(part))
        elif re.search(r"[<>=]", part):
            limits.append(part)
        elif size is None and "x" in part:
            size = [side.strip() for side in part.split("x")]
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


COMMON_OPENING_LIMIT = 6


def suggested_openings(sizes: Mapping[tuple[int, int, bool], int]) -> tuple[str, ...]:
    """The expressions worth offering for a listing, given its builds by width, height and flippability.

    These are the most common sizes, smallest first, then the patterns doors are built in.
    Flippable doors count 3x4 and 4x3 as one size. Their wide and n-1 patterns would repeat
    tall and n+1, so a listing of only flippable doors leaves those out.
    """
    by_size: dict[tuple[int, int], int] = {}
    for (width, height, flippable), builds in sizes.items():
        key = (min(width, height), max(width, height)) if flippable else (width, height)
        by_size[key] = by_size.get(key, 0) + builds
    common = sorted(sorted(by_size, key=lambda size: -by_size[size])[:COMMON_OPENING_LIMIT])
    patterns = ["nxn", "nx(n+1)"]
    if not all(flippable for _, _, flippable in sizes):
        patterns += ["nx(n-1)", "wide", "tall"]
    return (*(f"{width}x{height}" for width, height in common), *patterns)
