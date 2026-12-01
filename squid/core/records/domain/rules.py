"""Ranking rules shared by record computation and release history."""

from squid.core.errors import InvalidStateError
from squid.core.records.domain.models import (
    DOOR_TIMING_METHODS,
    EXTENDER_TIMING_METHODS,
    BuildKind,
    RecordCriterion,
    TimingMethod,
)
from squid_i18n import md_tr


def timing_methods(kind: BuildKind) -> tuple[TimingMethod, ...]:
    """Return the timing slots in ranking order for a supported build kind."""
    if kind is BuildKind.DOOR:
        return DOOR_TIMING_METHODS
    if kind is BuildKind.EXTENDER:
        return EXTENDER_TIMING_METHODS
    kind_name = kind.value
    raise InvalidStateError(
        md_tr(
            t"records-fastest-records-unsupported = Fastest records are not supported for {kind_name}.",
        )
    )


def record_criteria(kind: BuildKind) -> tuple[RecordCriterion, ...]:
    """Return the criteria computed for a supported build kind."""
    shared = (
        RecordCriterion.FASTEST,
        RecordCriterion.SMALLEST,
        RecordCriterion.FASTEST_SMALLEST,
        RecordCriterion.SMALLEST_FASTEST,
        RecordCriterion.FRONTIER,
    )
    if kind is BuildKind.DOOR:
        return (RecordCriterion.FIRST, *shared)
    if kind is BuildKind.EXTENDER:
        return shared
    kind_name = kind.value
    raise InvalidStateError(md_tr(t"records-records-not-supported = Records are not supported for {kind_name}."))
