"""Publish measured configurations and their chronology at one opening or extender length."""

from collections.abc import Sequence

from squid.core.builds.domain.expansion_evaluation import PointStatus
from squid.core.records.application.computation.results import CategoryCandidates, ComputedRecordResult
from squid.core.records.domain import RecordCriterion, TitleFormatter
from squid.core.records.domain.door_comparison import DoorComparison
from squid.core.records.domain.entrant_builds import EntrantBuilds
from squid.core.records.domain.frontier import ranked_timings, reconstruct_frontier_history, resolve_frontier


def compute_frontier_record(
    category: CategoryCandidates,
    version_id: int | None,
    formatter: TitleFormatter,
    door: DoorComparison | None,
    methods: Sequence[str],
    *,
    history: bool = True,
) -> ComputedRecordResult:
    """Resolve the frontier; without `history`, leave its chronology empty."""
    configs = door.configurations if door else ()
    if door is None:
        candidates = category.candidates
        points = resolve_frontier(candidates, methods)
    else:
        candidates = tuple(c.as_candidate() for c in configs if c.membership is PointStatus.SUPPORTED)
        configuration_points = door.frontier_configurations
        assert configuration_points is not None
        points = EntrantBuilds(candidates).frontier(configuration_points)

    chronology = reconstruct_frontier_history(candidates, methods) if history else ()
    entrants = tuple(c for c in candidates if c.fixed_volume is not None or ranked_timings(c, methods) is not None)
    complete = all(c.completion_at is not None for c in entrants) and all(
        c.membership is not PointStatus.UNRESOLVED for c in configs
    )
    return ComputedRecordResult(
        RecordCriterion.FRONTIER,
        version_id,
        category,
        formatter.format_record(RecordCriterion.FRONTIER, category.category_text),
        points.as_record(),
        history_complete=complete,
        door=door,
        frontier=points,
        history=chronology,
        frontier_entrants=frozenset(c.build_id for c in entrants),
    )
