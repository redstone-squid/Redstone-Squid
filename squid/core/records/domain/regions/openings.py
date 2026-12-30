"""Winning regions in integer opening coordinates. Bounds are inclusive."""

from dataclasses import dataclass
from typing import Literal, Self

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from squid.core.builds.domain.openings import Opening, OpeningCondition, OpeningGrid, OpeningStep
from squid.core.records.domain.models import Ranking
from squid.core.records.domain.regions.widths import RegionAnalysisStatus


@dataclass(frozen=True, slots=True)
class OpeningLine:
    """Integer opening coordinates at index n are intercept + n * direction."""

    intercept: Opening
    direction: Opening

    def opening(self, index: int) -> Opening:
        x, y, z = self.intercept
        a, b, c = self.direction
        return x + index * a, y + index * b, z + index * c

    def index(self, opening: Opening) -> int | None:
        axis = next(i for i, delta in enumerate(self.direction) if delta)
        index, remainder = divmod(opening[axis] - self.intercept[axis], self.direction[axis])
        return index if not remainder and self.opening(index) == opening else None

    def grid(self, first: int, last: int | None, stride: int = 1) -> OpeningGrid:
        """Represent consecutive solution indices as a region in opening coordinates."""
        origin = self.opening(first)
        steps = None if last is None else (last - first) // stride
        if steps == 0:
            return OpeningGrid(origin=origin)
        a, b, c = self.direction
        return OpeningGrid(origin=origin, steps=(OpeningStep(delta=(a * stride, b * stride, c * stride), last=steps),))


class WinningSizes(BaseModel):
    """Openings sharing a ranking and the configurations that earned it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    domain: OpeningGrid
    ranking: Ranking = Field(validation_alias=AliasChoices("ranking", "resolution"))
    configurations: tuple[tuple[int, int | None], ...]
    excluded_lines: tuple[OpeningGrid, ...] = ()
    conditions: tuple[OpeningCondition, ...] = ()

    @property
    def holder_ids(self) -> tuple[int, ...]:
        return self.ranking.holder_ids

    def contains(self, opening: Opening) -> bool:
        return (
            self.domain.contains(opening)
            and not any(line.contains(opening) for line in self.excluded_lines)
            and all(condition.contains(opening) for condition in self.conditions)
        )

    def covers(self, other: WinningSizes) -> bool:
        """Whether this region is known to have every opening of `other`.

        A region with exclusions or conditions is only known to cover an identical one.
        """
        if self.excluded_lines or self.conditions:
            return (self.domain, self.excluded_lines, self.conditions) == (
                other.domain,
                other.excluded_lines,
                other.conditions,
            )
        return self.domain.covers(other.domain)


class DoorRegionResult(BaseModel):
    """An exact partition of awarded openings or an explicit unsuccessful analysis.

    `unclear_build_ids` are expandable doors that might support more openings than their source
    settles. They compete only where it does, as in point lookups.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    status: RegionAnalysisStatus
    regions: tuple[WinningSizes, ...] = ()
    unclear_build_ids: tuple[int, ...] = Field(
        default=(), validation_alias=AliasChoices("unclear_build_ids", "unsettled_build_ids")
    )
    diagnostic: str | None = None

    @property
    def build_ids(self) -> tuple[int, ...]:
        """The builds the result names: every holder, then the unclear doors."""
        holders = (build_id for region in self.regions for build_id in region.holder_ids)
        return tuple(dict.fromkeys((*holders, *self.unclear_build_ids)))

    def at_depth(self, depth: int) -> Self:
        """Keep the openings of one depth.

        A region whose width or height changes along with its depth makes the result unsupported.
        """
        regions: list[WinningSizes] = []
        for region in self.regions:
            grid = region.domain
            axis = next((i for i, step in enumerate(grid.steps) if step.delta[2]), None)
            if axis is not None:
                step = grid.steps[axis]
                if step.delta[0] or step.delta[1]:
                    msg = "Openings that change width or height with depth can't be read at one depth."
                    return self.model_copy(
                        update={"status": RegionAnalysisStatus.UNSUPPORTED, "regions": (), "diagnostic": msg}
                    )
                index, remainder = divmod(depth - grid.origin[2], step.delta[2])
                if remainder or index < 0 or (step.last is not None and index > step.last):
                    continue
                grid = grid.slice(axis, index, index)
            if grid.origin[2] == depth:
                regions.append(region.model_copy(update={"domain": grid}))
        return self.model_copy(update={"regions": tuple(regions)})

    def at(self, opening: Opening) -> WinningSizes | None:
        return next((region for region in self.regions if region.contains(opening)), None)
