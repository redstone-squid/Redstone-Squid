"""A batch of computed titles to publish, and what publishing it changed."""

from dataclasses import dataclass

from squid.core.builds.domain.models import BuildKind
from squid.core.records.application.computation.release_history import ReleasePeriod
from squid.core.records.application.computation.results import ComputedRecordResult
from squid.core.records.application.doors.region_computation import ComputedDoorRegions
from squid.core.records.domain.categories import ScopedCategory


@dataclass(frozen=True, slots=True)
class ComputationBatch:
    """The recomputed records of some categories of one build kind.

    `affected_categories` is the affected set. Records in it that `records` leaves out have
    no competitors and retire. `expected_changes` is set by an audit: the categories
    pending changes account for, so a change outside them is drift.
    """

    rules_revision_id: int
    kind: BuildKind
    input_generation: int
    affected_categories: frozenset[ScopedCategory]
    records: tuple[ComputedRecordResult, ...]
    expected_changes: frozenset[ScopedCategory] | None = None
    full: bool = False
    door_regions: tuple[ComputedDoorRegions, ...] | None = None
    """Every active regional record query at this generation, or None when omitted from this batch."""
    release_periods: tuple[ReleasePeriod, ...] = ()
    """Release results of every title whose category key is in `affected_categories`."""
    titles: tuple[ComputedRecordResult, ...] = ()
    """One result per title in `release_periods`, to name it. Unlike `records`, it includes
    titles that only releases outside every catalogue scope rank."""


@dataclass(frozen=True, slots=True)
class RebuildSummary:
    """What one or more batches published.

    `records` counts the titles recomputed with competitors, `changed` those whose
    holders changed in some scope, and `retired` those left without competitors.
    `drift` counts audit differences that no pending change explained.
    """

    run_ids: tuple[int, ...] = ()
    records: int = 0
    changed: int = 0
    retired: int = 0
    with_gaps: int = 0
    drift: int = 0

    def __add__(self, other: RebuildSummary) -> RebuildSummary:
        return RebuildSummary(
            self.run_ids + other.run_ids,
            self.records + other.records,
            self.changed + other.changed,
            self.retired + other.retired,
            self.with_gaps + other.with_gaps,
            self.drift + other.drift,
        )


@dataclass(frozen=True, slots=True)
class QueueProcessSummary:
    """The build kinds whose queued work was published."""

    kinds: tuple[BuildKind, ...]
    rebuild: RebuildSummary | None
