"""Sets of door openings in integer width, height and depth coordinates. Bounds are inclusive."""

from collections.abc import Iterator
from itertools import count, product
from math import gcd, prod
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict

type Opening = tuple[int, int, int]


class OpeningGridError(ValueError):
    """These openings don't form grids."""


class OpeningStep(BaseModel):
    """Move all three coordinates together by this displacement, up to last times."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    delta: Opening
    last: int | None


def _moved(opening: Opening, delta: Opening) -> Opening:
    return opening[0] + delta[0], opening[1] + delta[1], opening[2] + delta[2]


def _scaled(delta: Opening, times: int) -> Opening:
    return delta[0] * times, delta[1] * times, delta[2] * times


_UNITS: tuple[Opening, ...] = ((1, 0, 0), (0, 1, 0), (0, 0, 1))


class OpeningGrid(BaseModel):
    """An origin and up to three independent steps with disjoint varying coordinates.

    For example, (3, 3, 2) with step (1, 1, 0) repeated up to 17 times
    describes square openings from 3 through 20, all two blocks deep.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    origin: Opening
    steps: tuple[OpeningStep, ...] = ()

    def indices(self, opening: Opening, *, bounded: bool = True) -> tuple[int, ...] | None:
        remaining = [value - origin for value, origin in zip(opening, self.origin, strict=True)]
        indices: list[int] = []
        for step in self.steps:
            pivot = next(i for i, delta in enumerate(step.delta) if delta)
            index, remainder = divmod(remaining[pivot], step.delta[pivot])
            if remainder or (bounded and (index < 0 or (step.last is not None and index > step.last))):
                return None
            for i, delta in enumerate(step.delta):
                remaining[i] -= index * delta
            indices.append(index)
        return None if any(remaining) else tuple(indices)

    def contains(self, opening: Opening) -> bool:
        return self.indices(opening) is not None

    def covers(self, other: OpeningGrid) -> bool:
        """Whether every opening of `other` is in this grid, if its steps only move forward through it."""
        start = self.indices(other.origin)
        if start is None:
            return False
        furthest: list[int | None] = list(start)
        for step in other.steps:
            following = self.indices(_moved(other.origin, step.delta), bounded=False)
            if following is None:
                return False
            for i, (first, second) in enumerate(zip(start, following, strict=True)):
                if second < first:
                    return False
                if second > first:
                    reached = furthest[i]
                    furthest[i] = (
                        None if reached is None or step.last is None else reached + step.last * (second - first)
                    )
        return all(
            step.last is None or (index is not None and index <= step.last)
            for step, index in zip(self.steps, furthest, strict=True)
        )

    def intersection(self, other: OpeningGrid) -> OpeningGrid | None:
        """The openings in both grids, which always form one grid, or None when they share none."""
        still = tuple(axis for axis in range(3) if not any(step.delta[axis] for step in other.steps))
        grid: OpeningGrid | None = self
        for step in (*(OpeningStep(delta=_UNITS[axis], last=0) for axis in still), *other.steps):
            if grid is not None:
                grid = grid._along(other.origin, step)
        return grid

    def _along(self, start: Opening, line: OpeningStep) -> OpeningGrid | None:
        """Keep the openings whose sides agree with `start` moved some number of times by `line`.

        Sides that `line` doesn't move are left alone. The steps that share a side with it have to
        move together, so they become one step.
        """
        # `times` counts moves along the line: at least `low`, and `residue` modulo `stride`.
        low, high, residue, stride = 0, line.last, 0, 1
        joined = [step for step in self.steps if any(a and b for a, b in zip(step.delta, line.delta, strict=True))]
        required: set[tuple[int, int]] = set()
        """Pairs (a, b) that need a * times == b."""
        for axis, moved in enumerate(line.delta):
            if moved and not any(step.delta[axis] for step in joined):
                required.add((moved, self.origin[axis] - start[axis]))
        for step in joined:
            (pivot, *others) = (i for i in range(3) if step.delta[i] and line.delta[i])
            size, moved, ahead = step.delta[pivot], line.delta[pivot], start[pivot] - self.origin[pivot]
            # This step's index is (ahead + moved * times) / size.
            low = max(low, -(ahead // moved))
            if step.last is not None:
                furthest = (step.last * size - ahead) // moved
                high = furthest if high is None else min(high, furthest)
            divisor = gcd(moved, size)
            if ahead % divisor:
                return None
            modulus = size // divisor
            wanted = -(ahead // divisor) * pow(moved // divisor, -1, modulus) % modulus
            shared = gcd(stride, modulus)
            if (wanted - residue) % shared:
                return None
            residue += stride * ((wanted - residue) // shared * pow(stride // shared, -1, modulus // shared))
            stride = stride * modulus // shared
            residue %= stride
            for i in others:
                required.add(
                    (
                        moved * step.delta[i] - line.delta[i] * size,
                        (start[i] - self.origin[i]) * size - ahead * step.delta[i],
                    )
                )
        for factor, total in required:
            if factor == 0:
                if total:
                    return None
                continue
            if total % factor:
                return None
            times = total // factor
            low, high = max(low, times), times if high is None else min(high, times)
        first = low + (residue - low) % stride
        if high is not None and first > high:
            return None
        origin, delta = self.origin, (0, 0, 0)
        for step in joined:
            pivot = next(i for i in range(3) if step.delta[i] and line.delta[i])
            size, moved = step.delta[pivot], line.delta[pivot]
            index = (start[pivot] - self.origin[pivot] + moved * first) // size
            origin = _moved(origin, _scaled(step.delta, index))
            delta = _moved(delta, _scaled(step.delta, moved * stride // size))
        steps = [step for step in self.steps if step not in joined]
        if joined and (high is None or first + stride <= high):
            steps.append(OpeningStep(delta=delta, last=None if high is None else (high - first) // stride))
        return OpeningGrid(origin=origin, steps=tuple(steps))

    @property
    def last(self) -> Opening | None:
        """The opening furthest from the origin. None when a step has no last."""
        opening = self.origin
        for step in self.steps:
            if step.last is None:
                return None
            opening = _moved(opening, _scaled(step.delta, step.last))
        return opening

    def openings(self) -> Iterator[Opening]:
        """Every opening, fewest steps from the origin first. Endless when a step has no last."""
        if not self.steps:
            yield self.origin
            return
        *others, final = self.steps
        furthest = None if any(step.last is None for step in self.steps) else sum(step.last or 0 for step in self.steps)
        for total in count() if furthest is None else range(furthest + 1):
            for indices in product(*(range(min(total, total if s.last is None else s.last) + 1) for s in others)):
                index = total - sum(indices)
                if index < 0 or (final.last is not None and index > final.last):
                    continue
                opening = _moved(self.origin, _scaled(final.delta, index))
                for step, times in zip(others, indices, strict=True):
                    opening = _moved(opening, _scaled(step.delta, times))
                yield opening

    def around(self, opening: Opening) -> tuple[Opening, Opening]:
        """The largest opening that fits inside `opening` and the smallest it fits inside, as near as the grid gets."""
        below = above = self.origin
        for step in self.steps:
            gaps = [
                (value - origin, delta)
                for value, origin, delta in zip(opening, self.origin, step.delta, strict=True)
                if delta
            ]
            fits = max(0, min(gap // delta for gap, delta in gaps))
            covers = max(0, *(-(-gap // delta) for gap, delta in gaps))
            if step.last is not None:
                fits, covers = min(fits, step.last), min(covers, step.last)
            below = _moved(below, _scaled(step.delta, fits))
            above = _moved(above, _scaled(step.delta, covers))
        return below, above

    def flipped(self) -> OpeningGrid:
        """The same grid with width and height swapped."""

        def flip(opening: Opening) -> Opening:
            width, height, depth = opening
            return height, width, depth

        steps = tuple(OpeningStep(delta=flip(step.delta), last=step.last) for step in self.steps)
        return OpeningGrid(origin=flip(self.origin), steps=steps)

    def slice(self, axis: int, first: int, last: int | None) -> Self:
        step = self.steps[axis]
        origin = tuple(a + first * b for a, b in zip(self.origin, step.delta, strict=True))
        steps = self.steps[:axis]
        if last != first:
            steps += (OpeningStep(delta=step.delta, last=None if last is None else last - first),)
        return self.model_copy(update={"origin": origin, "steps": steps + self.steps[axis + 1 :]})

    def without(self, opening: Opening) -> Iterator[OpeningGrid]:
        """Split around a single exceptional opening, preserving unbounded tails."""
        indices = self.indices(opening)
        if indices is None:
            yield self
            return
        grid = self
        for index in indices:
            last = grid.steps[0].last
            if index:
                yield grid.slice(0, 0, index - 1)
            if last is None or index < last:
                yield grid.slice(0, index + 1, last)
            grid = grid.slice(0, index, index)


class OpeningCondition(BaseModel):
    """Sign of an integer polynomial in opening width, height, and depth."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    terms: tuple[tuple[Opening, int], ...]
    sign: Literal[-1, 0, 1]

    def contains(self, opening: Opening) -> bool:
        value = sum(
            coefficient * prod(axis**power for axis, power in zip(opening, powers, strict=True))
            for powers, coefficient in self.terms
        )
        return (value > 0) - (value < 0) == self.sign
