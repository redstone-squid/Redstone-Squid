"""Publish measured configurations and their chronology at one opening or extender length."""

from collections.abc import Sequence

from squid.core.builds.domain.expansion_evaluation import PointStatus
from squid.core.records.application.models import CategoryCandidates, ComputedRecordResult, FrontierEntrant
from squid.core.records.domain import RecordCriterion, TitleFormatter, VersionScope
from squid.core.records.domain.door_evidence import DoorRecordEvidence
from squid.core.records.domain.frontier import ranked_timings, reconstruct_frontier_history, resolve_frontier


def compute_frontier_record(
    category: CategoryCandidates,
    scope: VersionScope,
    version_id: int | None,
    formatter: TitleFormatter,
    evidence: DoorRecordEvidence | None,
    methods: Sequence[str],
) -> ComputedRecordResult:
    configs = evidence.evaluation.configurations if evidence else ()
    configuration_points = None
    if evidence is None:
        candidates = category.candidates
        points = resolve_frontier(candidates, methods)
    else:
        candidates = tuple(c.as_candidate() for c in configs if c.membership is PointStatus.SUPPORTED)
        configuration_points = evidence.evaluation.frontier_configurations
        assert configuration_points is not None
        points = configuration_points.by_build(lambda i: configs[i].build_id)

    history = reconstruct_frontier_history(candidates, methods)
    if configs:
        history = tuple(period.by_build(lambda i: configs[i].build_id) for period in history)
    entrants = tuple(
        FrontierEntrant(
            configs[c.build_id].build_id if configs else c.build_id,
            c.fixed_volume,
            timings,
            configs[c.build_id].branch_index if configs else None,
            configs[c.build_id].parameters if configs else (),
            c.completion_at,
        )
        for c in candidates
        if c.fixed_volume is not None and (timings := ranked_timings(c, methods)) is not None
    )
    complete = all(e.completion_at is not None for e in entrants) and all(
        c.membership is not PointStatus.UNRESOLVED for c in configs
    )
    return ComputedRecordResult(
        RecordCriterion.FRONTIER,
        scope,
        version_id,
        category,
        formatter.format_record(RecordCriterion.FRONTIER, category.category_text),
        points.as_record(),
        history_complete=complete,
        door_evidence=evidence,
        frontier=points,
        frontier_configurations=configuration_points,
        frontier_history=history,
        frontier_candidates=entrants,
    )
