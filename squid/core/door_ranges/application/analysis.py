"""Smallest-door queries that vary opening width at a fixed height and depth."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Self

from pydantic import AliasChoices, Field, field_validator, model_validator

from squid.core.builds.domain.openings import OpeningGrid
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.doors.lines import DoorLineAnalysis, DoorRegionConfiguration, analyze_door_line
from squid.core.records.application.doors.live import DoorRecordCategory, LookupDimension
from squid.core.records.application.metrics import RecordHolderSummary
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.models import RecordCriterion
from squid.core.records.domain.regions.openings import OpeningLine
from squid.core.records.domain.regions.widths import (
    DEFAULT_REGION_LIMITS,
    RegionLimits,
    SmallestRegionAnalysis,
)


class DoorRangeQuery(DoorRecordCategory):
    """A smallest-record query varying width at fixed opening height and depth.

    Set version_id to fix the Minecraft version, or follow_current_version to
    resolve the shared pin on each refresh. Leave both unset to include all versions.
    """

    follow_current_version: bool = False
    axis: Literal["width"] = "width"
    criterion: Literal[RecordCriterion.SMALLEST] = Field(
        default=RecordCriterion.SMALLEST, validation_alias=AliasChoices("criterion", "base_title")
    )
    height: LookupDimension
    depth: LookupDimension = 1
    minimum: LookupDimension = 1
    maximum: LookupDimension | None = None

    @field_validator("height", "depth", "minimum", "maximum", mode="before")
    @classmethod
    def validate_dimensions(cls, value: object) -> object:
        if value is not None and type(value) is not int:
            msg = "Opening dimensions and bounds must be integers."
            raise ValueError(msg)
        return value

    @property
    def domain(self) -> OpeningGrid:
        """The requested openings, with width varying and height and depth fixed."""
        return OpeningLine((0, self.height, self.depth), (1, 0, 0)).grid(self.minimum, self.maximum)

    def covers(
        self, identity: CategoryIdentity, version_id: int | None, *, current_version_id: int | None = None
    ) -> bool:
        """Whether this query includes the opening at the record's concrete release."""
        if self.follow_current_version and current_version_id is None:
            return False
        if not isinstance(identity.shape, DoorShape) or identity.shape.opening is None:
            return False
        width, height, depth = identity.shape.opening
        effective_version = current_version_id if self.follow_current_version else self.version_id
        return (
            effective_version == version_id
            and self.domain.contains((width, height, depth))
            and self.identity_for_opening((width, height, depth)) == identity
        )

    @model_validator(mode="after")
    def validate_width_bounds(self) -> Self:
        if self.follow_current_version and self.version_id is not None:
            msg = "Choose a fixed version or follow current, not both."
            raise ValueError(msg)
        if self.maximum is not None and self.maximum < self.minimum:
            msg = "The maximum width cannot be smaller than the minimum width."
            raise ValueError(msg)
        return self


@dataclass(frozen=True, slots=True)
class RangeTag:
    """A tag a range query names; `operator` and `value` are set for a restriction threshold."""

    id: int
    name: str
    slug: str
    operator: str | None = None
    value: str | None = None


@dataclass(frozen=True, slots=True)
class RangeLabels:
    """Names for the tags and version a range query refers to by ID; deleted tags are left out."""

    types: tuple[RangeTag, ...] = ()
    restrictions: tuple[RangeTag, ...] = ()
    version: str | None = None


@dataclass(frozen=True, slots=True)
class DoorRangeResult:
    """A live analysis of approved facts, without a persistent record identity.

    `holders` summarizes every public build that holds a region.
    """

    query: DoorRangeQuery
    evaluated_at: datetime
    analysis: SmallestRegionAnalysis
    configurations: tuple[DoorRegionConfiguration, ...]
    labels: RangeLabels = field(default_factory=RangeLabels, kw_only=True)
    holders: tuple[RecordHolderSummary, ...] = field(default=(), kw_only=True)


def analyze_door_widths(
    sources: Sequence[CandidateBuild],
    *,
    height: int,
    depth: int = 1,
    minimum: int = 1,
    maximum: int | None = None,
    limits: RegionLimits = DEFAULT_REGION_LIMITS,
) -> DoorLineAnalysis:
    """Analyze candidates already filtered by orientation, tags and version.

    Families may vary along multiple axes; this query varies opening width only.
    Fixed candidates require typed door_opening dimensions. Failure returns no
    partial awards and includes the configuration responsible when identifiable.
    """
    return analyze_door_line(sources, OpeningLine((0, height, depth), (1, 0, 0)), minimum, maximum, limits)
