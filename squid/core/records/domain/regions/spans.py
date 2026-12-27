"""Sets of door openings that records are named after, such as every 3 high door."""

from enum import StrEnum
from itertools import combinations
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_core import PydanticCustomError

from squid.core.builds.domain.expansion_evaluation import NormalizedBranch
from squid.core.builds.domain.expansion_math import Polynomial
from squid.core.builds.domain.openings import Opening
from squid.core.records.domain.regions.openings import OpeningLine

_INVALID_VALUE = "value_error"


class SpanShape(StrEnum):
    """What the openings of a span share."""

    HEIGHT = "height"
    """One height at any width."""
    WIDTH = "width"
    """One width at any height."""
    SQUARE = "square"
    """Equal width and height."""
    ANY = "any"
    """Any width and height."""


class OpeningSpan(BaseModel):
    """Openings of one depth, named by what stays fixed among them.

    `size` is the shared height or width in blocks. Square and unrestricted spans have none.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    shape: SpanShape
    size: int | None = Field(default=None, ge=1, le=2**31 - 1)
    depth: int = Field(default=1, ge=1, le=2**31 - 1)

    @model_validator(mode="after")
    def validate_size(self) -> Self:
        if (self.size is not None) != (self.shape in (SpanShape.HEIGHT, SpanShape.WIDTH)):
            msg = "Only spans of one height or width have a size."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        return self

    @classmethod
    def from_branch(cls, branch: NormalizedBranch) -> Self | None:
        """The span an expandable door's opening formulas describe, or None when they fit none.

        `n x 3` is 3 high, `n x n` is square, and `w x h` is any size. Openings whose depth varies
        or whose width and height depend on each other, such as `n x (n+1)`, have no span.
        """
        if len(branch.opening) != 3:
            return None
        axes = [axis for axis in branch.opening if isinstance(axis, Polynomial) and axis.degree <= 1]
        if len(axes) != 3:
            return None
        width, height = axes[:2]
        sizes = [_constant(axis) for axis in axes]
        if sizes[2] is None:
            return None
        if width.degree and height.degree:
            if width == height:
                return cls(shape=SpanShape.SQUARE, depth=sizes[2])
            return cls(shape=SpanShape.ANY, depth=sizes[2]) if _independent(width, height) else None
        if width.degree and sizes[1] is not None:
            return cls(shape=SpanShape.HEIGHT, size=sizes[1], depth=sizes[2])
        if height.degree and sizes[0] is not None:
            return cls(shape=SpanShape.WIDTH, size=sizes[0], depth=sizes[2])
        return None

    @property
    def line(self) -> OpeningLine | None:
        """The span's openings from 1 block up, or None for a span of any width and height."""
        match self.shape:
            case SpanShape.HEIGHT:
                assert self.size is not None
                return OpeningLine((0, self.size, self.depth), (1, 0, 0))
            case SpanShape.WIDTH:
                assert self.size is not None
                return OpeningLine((self.size, 0, self.depth), (0, 1, 0))
            case SpanShape.SQUARE:
                return OpeningLine((0, 0, self.depth), (1, 1, 0))
            case SpanShape.ANY:
                return None

    @property
    def sort_key(self) -> tuple[int, int, int]:
        """Lists spans by height, by width, squares, then any size."""
        return list(SpanShape).index(self.shape), self.size or 0, self.depth

    @property
    def title_size(self) -> str:
        """How record titles write the span, such as `3 high` or `n x n x 2`."""
        match self.shape:
            case SpanShape.HEIGHT:
                size = f"{self.size} high"
            case SpanShape.WIDTH:
                size = f"{self.size} wide"
            case SpanShape.SQUARE:
                size = "n \N{MULTIPLICATION SIGN} n"
            case SpanShape.ANY:
                size = "w \N{MULTIPLICATION SIGN} h"
        if self.depth == 1:
            return size
        if self.size is None:
            return f"{size} \N{MULTIPLICATION SIGN} {self.depth}"
        return f"{size} {self.depth} deep"

    def contains(self, opening: Opening) -> bool:
        width, height, depth = opening
        if depth != self.depth:
            return False
        match self.shape:
            case SpanShape.HEIGHT:
                return height == self.size
            case SpanShape.WIDTH:
                return width == self.size
            case SpanShape.SQUARE:
                return width == height
            case SpanShape.ANY:
                return True

    def meets(self, other: OpeningSpan) -> bool:
        """Whether the two spans share an opening."""
        return self.depth == other.depth and (self.shape is not other.shape or self.size == other.size)


def _constant(axis: Polynomial) -> int | None:
    if axis.degree:
        return None
    value = axis.evaluate((0,) * len(axis.variables))
    return value.numerator if value.denominator == 1 and 1 <= value < 2**31 else None


def _independent(width: Polynomial, height: Polynomial) -> bool:
    """Whether the two linear formulas can change separately."""
    rows = [dict(axis.terms) for axis in (width, height)]
    units = {powers for row in rows for powers in row if any(powers)}
    a, b = rows
    return any(a.get(i, 0) * b.get(j, 0) != a.get(j, 0) * b.get(i, 0) for i, j in combinations(units, 2))
