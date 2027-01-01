"""Ranking rules shared by record computation and release history."""

from squid.core.builds.domain.models import BuildKind
from squid.core.records.domain.models import RecordCriterion, timing_methods

__all__ = ["record_criteria", "timing_methods"]


def record_criteria(kind: BuildKind) -> tuple[RecordCriterion, ...]:
    """Return the criteria computed for a supported build kind."""
    shared = (
        RecordCriterion.FASTEST,
        RecordCriterion.SMALLEST,
        RecordCriterion.FASTEST_SMALLEST,
        RecordCriterion.SMALLEST_FASTEST,
        RecordCriterion.FRONTIER,
    )
    if kind in (BuildKind.DOOR, BuildKind.ENTRANCE):
        return (RecordCriterion.FIRST, *shared)
    if kind is BuildKind.EXTENDER:
        return shared
    if kind is BuildKind.FLYING_MACHINE:
        return (RecordCriterion.SMALLEST, RecordCriterion.FASTEST, RecordCriterion.FRONTIER)
    return (RecordCriterion.FIRST, RecordCriterion.SMALLEST)
