"""Reconstruct record ownership intervals from completion evidence."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import groupby

from squid.core.builds.domain.expansion_evaluation import PointStatus
from squid.core.records.application.models import HolderHistoryEntry
from squid.core.records.domain.door_evidence import LiveDoorRecord
from squid.core.records.domain.frontier import FrontierPeriod, reconstruct_frontier_history
from squid.core.records.domain.models import DOOR_TIMING_METHODS, Candidate, RecordCriterion
from squid.core.records.domain.resolution import resolve_record


def reconstruct_history(
    criterion: RecordCriterion,
    methods: Sequence[str],
    candidates: Sequence[Candidate],
) -> tuple[HolderHistoryEntry, ...]:
    """Reconstruct holder changes from today's facts and known completion dates.

    Builds completed at the same time enter together, and undated builds are
    omitted. These intervals are reconstructed evidence, not an audit log of
    previously published results.
    """
    # A depth contender cannot start a holder period. Replaying its hypothetical
    # result at every completion date would only reconstruct discarded gaps.
    needs_volume = criterion in (
        RecordCriterion.SMALLEST,
        RecordCriterion.SMALLEST_FASTEST,
        RecordCriterion.FASTEST_SMALLEST,
    )
    dated = sorted(
        (
            candidate
            for candidate in candidates
            if candidate.completion_at is not None and (not needs_volume or candidate.minimum_volume is None)
        ),
        key=_known_completion,
    )
    active: list[Candidate] = []
    periods: list[HolderHistoryEntry] = []
    for completion_at, group in groupby(dated, key=_known_completion):
        active.extend(group)
        resolution = resolve_record(criterion, active, methods)
        if not resolution:
            continue
        if periods and periods[-1].held_until is None and periods[-1].build_ids == resolution.holder_ids:
            continue
        if periods and periods[-1].held_until is None:
            previous = periods[-1]
            periods[-1] = replace(previous, held_until=completion_at)
        periods.append(
            HolderHistoryEntry(
                build_ids=resolution.holder_ids,
                held_from=completion_at,
                held_until=None,
            )
        )
    return tuple(periods)


def _known_completion(candidate: Candidate) -> datetime:
    assert candidate.completion_at is not None
    return candidate.completion_at


@dataclass(frozen=True, slots=True)
class DoorHolderPeriod(HolderHistoryEntry):
    """Winning configurations when this holder period began."""

    configuration_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class DoorHolderHistory:
    periods: tuple[DoorHolderPeriod, ...]
    complete: bool
    frontier_periods: tuple[FrontierPeriod, ...] = ()

    @classmethod
    def reconstruct(cls, record: LiveDoorRecord) -> DoorHolderHistory:
        """Replay dated configurations, merging adjacent periods with the same builds."""
        supported = [c for c in record.configurations if c.membership is PointStatus.SUPPORTED]
        complete = all(c.completion_at is not None for c in supported) and not any(
            c.membership is PointStatus.UNRESOLVED for c in record.configurations
        )
        if record.criterion is RecordCriterion.FRONTIER:
            frontier = reconstruct_frontier_history((c.as_candidate() for c in supported), DOOR_TIMING_METHODS)
            return cls((), complete, tuple(p.by_build(lambda i: record.configurations[i].build_id) for p in frontier))
        periods: list[DoorHolderPeriod] = []
        for entry in reconstruct_history(record.criterion, DOOR_TIMING_METHODS, [c.as_candidate() for c in supported]):
            holders = tuple(sorted({record.configurations[i].build_id for i in entry.build_ids}))
            if periods and periods[-1].build_ids == holders:
                periods[-1] = replace(periods[-1], held_until=entry.held_until)
            else:
                periods.append(DoorHolderPeriod(holders, entry.held_from, entry.held_until, entry.build_ids))
        return cls(tuple(periods), complete)
