"""Ranking rules shared by record computation and release history."""

from squid.core.records.domain.models import (
    DOOR_TIMING_METHODS,
    EXTENDER_TIMING_METHODS,
    BuildKind,
    RecordCriterion,
    TimingMethod,
)


def timing_methods(kind: BuildKind) -> tuple[TimingMethod, ...]:
    """Return the timing slots in ranking order for a supported build kind."""
    if kind in (BuildKind.DOOR, BuildKind.ENTRANCE):
        return DOOR_TIMING_METHODS
    if kind is BuildKind.EXTENDER:
        return EXTENDER_TIMING_METHODS
    return ()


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
    return (RecordCriterion.FIRST, RecordCriterion.SMALLEST)
