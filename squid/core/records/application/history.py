"""Reconstruct record ownership intervals from completion evidence."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import groupby

from squid.core.builds.domain.expansion_evaluation import PointStatus
from squid.core.records.domain.door_evidence import LiveDoorRecord
from squid.core.records.domain.frontier import HolderPeriod, reconstruct_frontier_history
from squid.core.records.domain.models import DOOR_TIMING_METHODS, Candidate, ConfigurationCandidate, RecordCriterion
from squid.core.records.domain.resolution import resolve_record


def reconstruct_history(
    criterion: RecordCriterion,
    methods: Sequence[str],
    candidates: Sequence[Candidate],
) -> tuple[HolderPeriod, ...]:
    """Reconstruct holder changes from today's facts and known completion dates.

    Builds completed at the same time enter together, and undated builds are
    omitted. These intervals are reconstructed evidence, not an audit log of
    previously published results.
    """
    return _holder_periods(
        criterion,
        methods,
        candidates,
        lambda holders, date: HolderPeriod(tuple(sorted({c.build_id for c in holders})), date),
    )


def _holder_periods[C: Candidate](
    criterion: RecordCriterion,
    methods: Sequence[str],
    candidates: Sequence[C],
    period_for: Callable[[tuple[C, ...], datetime], HolderPeriod],
) -> tuple[HolderPeriod, ...]:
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
    entrants = {c.entrant_id: c for c in dated}
    active: list[C] = []
    periods: list[HolderPeriod] = []
    for completion_at, group in groupby(dated, key=_known_completion):
        active.extend(group)
        resolution = resolve_record(criterion, active, methods)
        if not resolution:
            continue
        period = period_for(tuple(entrants[id] for id in resolution.holder_ids), completion_at)
        if periods:
            if periods[-1].build_ids == period.build_ids:
                continue
            periods[-1] = replace(periods[-1], held_until=completion_at)
        periods.append(period)
    return tuple(periods)


def _known_completion(candidate: Candidate) -> datetime:
    assert candidate.completion_at is not None
    return candidate.completion_at


@dataclass(frozen=True, slots=True)
class DoorHolderHistory:
    periods: tuple[HolderPeriod, ...]
    complete: bool

    @classmethod
    def reconstruct(cls, record: LiveDoorRecord) -> DoorHolderHistory:
        """Replay dated configurations, merging adjacent periods with the same builds."""
        supported = [c.as_candidate() for c in record.configurations if c.membership is PointStatus.SUPPORTED]
        complete = all(c.completion_at is not None for c in supported) and not any(
            c.membership is PointStatus.UNRESOLVED for c in record.configurations
        )
        if record.criterion is RecordCriterion.FRONTIER:
            return cls(reconstruct_frontier_history(supported, DOOR_TIMING_METHODS), complete)

        def period_for(holders: tuple[ConfigurationCandidate, ...], date: datetime) -> HolderPeriod:
            builds = tuple(sorted({c.build_id for c in holders}))
            return HolderPeriod(builds, date, configuration_ids=tuple(c.configuration_id for c in holders))

        return cls(_holder_periods(record.criterion, DOOR_TIMING_METHODS, supported, period_for), complete)
