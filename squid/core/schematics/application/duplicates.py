"""Schematic duplicate detection policy and results."""

from dataclasses import dataclass
from typing import Literal

type DuplicateTier = Literal["identical", "structural-match", "near"]

_TIER_ORDER: dict[DuplicateTier, int] = {"identical": 0, "structural-match": 1, "near": 2}


@dataclass(frozen=True, slots=True, kw_only=True)
class DuplicateDetectionPolicy:
    metric_tolerance: float = 0.2
    near_distance: float = 1.0
    max_comparisons: int = 5
    result_limit: int = 3
    total_timeout_seconds: float = 15.0


@dataclass(frozen=True, slots=True)
class DuplicateScope:
    """The builds an upload is compared with.

    `public_only` keeps approved builds whose file anyone may open, for results a submitter sees.
    """

    exclude_build_id: int | None = None
    public_only: bool = False


ALL_BUILDS = DuplicateScope()


@dataclass(frozen=True, slots=True)
class DuplicateCandidate:
    """A previously submitted build whose schematic resembles the one under review."""

    build_id: int
    schematic_id: int
    tier: DuplicateTier
    footprint_distance: float
    detail: str | None = None

    @property
    def rank(self) -> tuple[int, float]:
        """Sorts the closest resemblance first."""
        return _TIER_ORDER[self.tier], self.footprint_distance
