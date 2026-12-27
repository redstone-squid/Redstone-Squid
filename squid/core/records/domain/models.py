"""Value objects used by record calculators."""

import re
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import override

from squid.core.errors import ValidationError
from squid.core.i18n import tr
from squid.core.versions.domain import Edition, MinecraftVersion


class RecordCriterion(StrEnum):
    """A metric by which records are classified."""

    FIRST = "first"
    FASTEST = "fastest"
    SMALLEST = "smallest"
    FASTEST_SMALLEST = "fastest_smallest"
    SMALLEST_FASTEST = "smallest_fastest"
    FRONTIER = "frontier"

    @classmethod
    def default(cls, available: Collection[RecordCriterion]) -> RecordCriterion:
        """The criterion to open when the visitor chose none of `available`, smallest when it is offered."""
        return next(
            (criterion for criterion in (cls.SMALLEST, cls.FASTEST, *cls) if criterion in available), cls.SMALLEST
        )

    def comparison_fields(self, kind: BuildKind) -> tuple[RecordFact, ...]:
        """Return the criterion's comparisons from primary metric to final tiebreaker."""
        timing = tuple(RecordFact(method) for method in timing_methods(kind))
        volume = (RecordFact.FIXED_VOLUME,)
        metrics = {
            RecordCriterion.FRONTIER: volume + timing,
            RecordCriterion.FIRST: (),
            RecordCriterion.FASTEST: timing,
            RecordCriterion.SMALLEST: volume,
            RecordCriterion.FASTEST_SMALLEST: volume + timing,
            RecordCriterion.SMALLEST_FASTEST: timing + volume,
        }
        return (*metrics[self], RecordFact.COMPLETION_AT)


DOOR_SIZE_PATTERN = r"^[1-9][0-9]*x[1-9][0-9]*(x[1-9][0-9]*)?$"
"""A door opening size as record categories spell it, such as `3x3`, or `3x3x2` when deeper than 1."""


class BuildKind(StrEnum):
    """A kind of redstone build recognized by the rules."""

    DOOR = "door"
    ENTRANCE = "entrance"
    EXTENDER = "extender"
    UTILITY = "utility"


@dataclass(frozen=True, slots=True)
class RecordRelease:
    """A release by its number, such as 1.21.5 for major 1, minor 21 and patch 5."""

    version_id: int
    major: int
    minor: int
    patch: int

    label: str | None = None

    @classmethod
    def from_version(cls, version_id: int, version: MinecraftVersion) -> RecordRelease:
        return cls(version_id, version.major, version.minor, version.patch, version.label)

    def name(self, edition: Edition) -> str:
        """The release's catalogue name, such as `Java 1.21.5`."""
        if self.label:
            return f"{edition} {self.label}"
        return f"{edition} {self.major}.{self.minor}.{self.patch}"


RELEASE_KEY = re.compile(
    r"[1-9][0-9]{0,3}|[12][0-9]{4}|3[01][0-9]{3}|32[0-6][0-9]{2}|327[0-5][0-9]|3276[0-7]",
)
"""A version scope key naming a release by ID, without leading zeros.

A key with a dot is a release number such as 1.21.5; other keys are aliases.

Release IDs are 16-bit, so a number above 32767 names nothing.
"""


class RecordVersionShortcut(StrEnum):
    """Built-in version selectors used by catalogue shortcuts."""

    ALL_TIME = "all_time"
    UP_TO_DATE = "up_to_date"


class TimingMethod(StrEnum):
    """Timing methods ordered by each build kind's rules."""

    OPENING = "opening"
    OPENING_VISIBLE = "opening_visible"
    CLOSING = "closing"
    CLOSING_VISIBLE = "closing_visible"
    OPENING_RESET = "opening_reset"
    CLOSING_RESET = "closing_reset"
    RETRACTION = "retraction"
    EXTENSION = "extension"
    RETRACTION_RESET = "retraction_reset"
    EXTENSION_RESET = "extension_reset"


class RecordFact(StrEnum):
    """A fact a record comparison reads, as gaps name it; timing facts share TimingMethod values."""

    COMPLETION_AT = "completion_at"
    FIXED_VOLUME = "fixed_volume"
    OPENING = "opening"
    OPENING_VISIBLE = "opening_visible"
    CLOSING = "closing"
    CLOSING_VISIBLE = "closing_visible"
    OPENING_RESET = "opening_reset"
    CLOSING_RESET = "closing_reset"
    RETRACTION = "retraction"
    EXTENSION = "extension"
    RETRACTION_RESET = "retraction_reset"
    EXTENSION_RESET = "extension_reset"


DOOR_TIMING_METHODS: tuple[TimingMethod, ...] = (
    TimingMethod.OPENING,
    TimingMethod.OPENING_VISIBLE,
    TimingMethod.CLOSING,
    TimingMethod.CLOSING_VISIBLE,
    TimingMethod.OPENING_RESET,
    TimingMethod.CLOSING_RESET,
)

EXTENDER_TIMING_METHODS: tuple[TimingMethod, ...] = (
    TimingMethod.RETRACTION,
    TimingMethod.EXTENSION,
    TimingMethod.RETRACTION_RESET,
    TimingMethod.EXTENSION_RESET,
)


def timing_methods(kind: str) -> tuple[TimingMethod, ...]:
    """Return timing slots in ranking and snapshot order. Unknown kinds have no slots."""
    if kind in (BuildKind.DOOR, BuildKind.ENTRANCE):
        return DOOR_TIMING_METHODS
    if kind == BuildKind.EXTENDER:
        return EXTENDER_TIMING_METHODS
    return ()


@dataclass(frozen=True, slots=True)
class TimingVariant:
    """One timing behavior in game ticks, with slots ordered by the build kind's methods.

    `None` means unknown. Negative reset times are allowed; the tuple must contain
    at least its primary timing slot.
    """

    values: tuple[int | None, ...]

    def __post_init__(self) -> None:
        if not self.values:
            msg = tr(
                t"records-timing-variant-minimum-items = A timing variant must "
                t"contain at least its primary timing method."
            )
            raise ValidationError(msg)


@dataclass(frozen=True, slots=True)
class CandidateGap:
    """A missing fact that could change who holds a record.

    The build either lost the comparison of `field` because the fact is unknown,
    or shares the record with builds that the fact could separate.
    """

    build_id: int
    field: RecordFact


@dataclass(frozen=True, slots=True)
class Candidate:
    """The fixed-volume and timing facts for one competing build."""

    build_id: int
    completion_at: datetime | None = None
    fixed_volume: int | None = None
    timing_variants: tuple[TimingVariant, ...] = ()
    minimum_volume: int | None = None
    """Width times height for a fixed build whose physical depth is unknown."""

    @property
    def entrant_id(self) -> int:
        """A fixed build enters once, under its own ID."""
        return self.build_id

    def with_dimensions(self, width: int | None, height: int | None, depth: int | None) -> Candidate:
        if width is None or height is None:
            return replace(self, fixed_volume=None, minimum_volume=None)
        area = width * height
        if depth is None:
            return replace(self, fixed_volume=None, minimum_volume=area)
        return replace(self, fixed_volume=area * depth, minimum_volume=None)

    def __post_init__(self) -> None:
        if any(volume is not None and volume <= 0 for volume in (self.fixed_volume, self.minimum_volume)):
            msg = tr(t"records-fixed-volume-positive = Fixed volume must be positive.")
            raise ValidationError(msg)


@dataclass(frozen=True, slots=True, kw_only=True)
class ConfigurationCandidate(Candidate):
    """One configuration competing independently on behalf of its build."""

    configuration_id: int

    @property
    @override
    def entrant_id(self) -> int:
        return self.configuration_id


@dataclass(frozen=True, slots=True)
class TimingReduction:
    """A build's slowest timing variant, or the known prefix of an unresolved comparison.

    `missing_index` is the slot that blocked variant selection. It can be `None`
    even when the selected variant contains unknown lower-priority timings.
    """

    timing: TimingVariant | None
    missing_index: int | None = None


@dataclass(frozen=True, slots=True)
class RecordResolution:
    """Who holds a category's record, who ties it, and which facts could change that.

    There is normally one holder. Builds share a record only when they also have
    identical, or all unknown, completion dates. Tied builds match the holders on
    every metric but were completed later. No holders means no build competes,
    so the record has no current result.
    """

    holder_ids: tuple[int, ...] = ()
    tied_ids: tuple[int, ...] = ()
    gaps: tuple[CandidateGap, ...] = ()

    def __post_init__(self) -> None:
        if not self.holder_ids and (self.tied_ids or self.gaps):
            msg = tr(t"records-title-holders-forbidden = Only a record with holders can have tied builds or gaps.")
            raise ValidationError(msg)

    def __bool__(self) -> bool:
        return bool(self.holder_ids)


class MaterializationSource(StrEnum):
    """How a persisted title definition entered the active catalogue."""

    EAGER = "eager"
    SEEDED = "seeded"
    PUBLIC_LOOKUP = "public_lookup"


class RecomputeTarget(StrEnum):
    """What a queued recompute covers.

    `kind` recomputes a whole build kind after a rules, version pin or tag change,
    where differences are expected. `backstop` does the same but reports each
    difference that no pending change explains as drift.
    """

    KIND = "kind"
    BACKSTOP = "backstop"
    BUILD = "build"
    RECORD = "record"


class RecordTagRole(StrEnum):
    """The role of a candidate tag."""

    RESTRICTION = "restriction"
    TYPE = "type"
    PATTERN = "pattern"
    CATEGORY = "category"
