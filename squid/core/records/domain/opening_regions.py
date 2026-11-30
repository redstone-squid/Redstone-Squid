"""Winning regions in integer opening coordinates. Bounds are inclusive."""

from collections.abc import Iterator
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict

from squid.core.records.domain.models import RecordResolution
from squid.core.records.domain.regions import RegionAnalysisStatus

type Opening = tuple[int, int, int]


class OpeningStep(BaseModel):
    """Move all three coordinates together by this displacement, up to last times."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    delta: Opening
    last: int | None


class OpeningGrid(BaseModel):
    """An origin and up to three independent steps with disjoint varying coordinates.

    For example, (3, 3, 2) with step (1, 1, 0) repeated up to 17 times
    describes square openings from 3 through 20, all two blocks deep.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    origin: Opening
    steps: tuple[OpeningStep, ...] = ()

    def indices(self, opening: Opening) -> tuple[int, ...] | None:
        remaining = [value - origin for value, origin in zip(opening, self.origin, strict=True)]
        indices: list[int] = []
        for step in self.steps:
            pivot = next(i for i, delta in enumerate(step.delta) if delta)
            index, remainder = divmod(remaining[pivot], step.delta[pivot])
            if remainder or index < 0 or (step.last is not None and index > step.last):
                return None
            for i, delta in enumerate(step.delta):
                remaining[i] -= index * delta
            indices.append(index)
        return None if any(remaining) else tuple(indices)

    def contains(self, opening: Opening) -> bool:
        return self.indices(opening) is not None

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


class DoorWinningRegion(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    domain: OpeningGrid
    resolution: RecordResolution
    configurations: tuple[tuple[int, int | None], ...]

    @property
    def holder_ids(self) -> tuple[int, ...]:
        return self.resolution.holder_ids

    def contains(self, opening: Opening) -> bool:
        return self.domain.contains(opening)


class DoorRegionResult(BaseModel):
    """An exact partition of awarded openings or an explicit unsuccessful analysis."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    status: RegionAnalysisStatus
    regions: tuple[DoorWinningRegion, ...] = ()
    diagnostic: str | None = None

    def at(self, opening: Opening) -> DoorWinningRegion | None:
        return next((region for region in self.regions if region.contains(opening)), None)
