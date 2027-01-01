"""Measurements shown for a record holder or a prospective competitor."""

from collections.abc import Sequence
from itertools import zip_longest
from typing import cast

from squid.core.builds.application.durations import TICKS_PER_SECOND
from squid.core.records.application.computation.results import ComputedRecordResult
from squid.core.records.domain import Candidate, RecordCriterion, reduce_timing_variants


def metric_snapshot(
    computed: ComputedRecordResult,
    candidate: Candidate,
    *,
    include_competitor: bool = False,
    configuration_ids: tuple[int, ...] | None = None,
) -> dict[str, object]:
    if (evaluation := computed.door) is not None:
        winners = evaluation.holder_configuration_ids if configuration_ids is None else configuration_ids
        configurations = tuple(
            c
            for c in evaluation.configurations
            if c.build_id == candidate.build_id
            and (c.id in winners or (include_competitor and candidate.build_id not in computed.ranking.holder_ids))
        )
        return configuration_metric_snapshot(
            computed.criterion, evaluation.opening, tuple(c.as_candidate() for c in configurations)
        )
    snapshot = fixed_metric_snapshot(computed.criterion, candidate)
    return snapshot | {"per_tile": True} if computed.category.per_tile else snapshot


def configuration_metric_snapshot(
    criterion: RecordCriterion, opening: tuple[int, int, int], configurations: Sequence[Candidate]
) -> dict[str, object]:
    """Keep the measurements that a build's winning configurations agree on at this opening."""
    metrics = tuple(fixed_metric_snapshot(criterion, candidate) for candidate in configurations)
    snapshot: dict[str, object] = {
        "opening": list(opening),
        "configuration_ids": [candidate.entrant_id for candidate in configurations],
    }
    for key in ("volume", "completion_at"):
        values = [metric[key] for metric in metrics if key in metric]
        if values:
            snapshot[key] = values[0] if all(value == values[0] for value in values) else None
    timings = [metric["timing"] for metric in metrics]
    if timings:
        snapshot["timing"] = None
        if all(isinstance(timing, list) for timing in timings):
            vectors = cast(list[list[int | None]], timings)
            snapshot["timing"] = [
                first if all(value == first for value in rest) else None for first, *rest in zip_longest(*vectors)
            ]
    return snapshot


def fixed_metric_snapshot(criterion: RecordCriterion, candidate: Candidate) -> dict[str, object]:
    snapshot: dict[str, object] = {"volume": candidate.fixed_volume}
    if criterion is RecordCriterion.FIRST:
        snapshot["completion_at"] = candidate.completion_at.isoformat() if candidate.completion_at is not None else None
    if candidate.pace is not None:
        return snapshot | {"speed": float(TICKS_PER_SECOND / candidate.pace)}
    reduction = reduce_timing_variants(candidate.timing_variants)
    snapshot["timing"] = list(reduction.timing.values) if reduction.timing is not None else None
    return snapshot
