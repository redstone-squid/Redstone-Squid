"""Rank a category with the same rules in workers and offline comparisons."""

from collections.abc import Iterator

from squid.core.records.application.computation.frontier import compute_frontier_record
from squid.core.records.application.computation.planning import EditionRecordPlan, Population, RecordPlanner
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.results import (
    CategoryCandidates,
    ComputedRecordResult,
    HolderHistoryEntry,
)
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.doors.categories import door_category_lookup
from squid.core.records.application.doors.live import (
    LiveDoorRecord,
    evaluate_door_record,
    resolve_door_configurations,
)
from squid.core.records.application.history import DoorHolderHistory, reconstruct_history
from squid.core.records.domain import (
    BuildKind,
    FormattedTitle,
    RecordCriterion,
    RulesTitleFormatter,
    TitleFormatter,
)
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.door_evidence import DoorParameterizationSource, DoorRecordEvidence
from squid.core.records.domain.resolution import resolve_record
from squid.core.records.domain.rules import record_criteria, timing_methods


class RecordCalculator:
    def __init__(self, formatter: TitleFormatter | None = None, category_limit: int = 8) -> None:
        self._formatter = formatter or RulesTitleFormatter()
        self.planner = RecordPlanner(self._formatter, category_limit)

    def rank_population(
        self,
        plan: EditionRecordPlan,
        population: Population,
        *,
        only: RecordCriterion | None = None,
        history: bool = True,
    ) -> Iterator[tuple[CategoryIdentity, list[ComputedRecordResult]]]:
        scope = self.planner.scope_categories(plan.snapshot, population.version_id, plan.edition)
        keys = scope.categories.keys() if plan.keys is None else plan.keys & scope.categories.keys()
        for key in sorted(keys):
            yield (
                key,
                self.resolve_category(
                    plan.snapshot, population.version_id, scope.categories[key], only=only, history=history
                ),
            )
            record_rebuild_checkpoint("ranking categories")

    def resolve_category(
        self,
        snapshot: RecordSnapshot,
        version_id: int | None,
        category: CategoryCandidates,
        *,
        include_empty: bool = False,
        history: bool = True,
        only: RecordCriterion | None = None,
    ) -> list[ComputedRecordResult]:
        """Resolve each criterion of a category, leaving out criteria without competitors.

        Without `history`, records skip reconstructing past holders, which costs more than ranking.
        """
        kind = snapshot.kind
        ids = {candidate.build_id for candidate in category.candidates}
        sources = tuple(
            source
            for source in snapshot.sources
            if source.candidate.build_id in ids and (version_id is None or version_id in source.version_ids)
        )
        families = tuple(source for source in sources if source.parameterization is not None)
        evaluation: LiveDoorRecord | None = None
        records: list[ComputedRecordResult] = []
        for criterion in record_criteria(kind):
            if only is not None and criterion is not only:
                continue
            evidence = None
            query = door_category_lookup(category.identity, criterion=criterion, version_id=version_id)
            if query is not None:
                evaluation = (
                    evaluate_door_record(query, sources, evaluated_at=snapshot.captured_at)
                    if evaluation is None
                    else resolve_door_configurations(
                        query, evaluation.configurations, evaluated_at=evaluation.evaluated_at
                    )
                )
                if families or criterion is RecordCriterion.FRONTIER:
                    evidence = DoorRecordEvidence(
                        evaluation=evaluation,
                        sources=tuple(
                            DoorParameterizationSource(
                                build_id=s.candidate.build_id, parameterization=s.parameterization
                            )
                            for s in families
                            if s.parameterization is not None
                        ),
                    )
            if criterion is RecordCriterion.FRONTIER:
                if not category.dimensions or (kind is BuildKind.DOOR and evidence is None):
                    continue
                record = compute_frontier_record(
                    category, version_id, self._formatter, evidence, timing_methods(kind), history=history
                )
                if record.resolution or include_empty:
                    records.append(record)
                continue
            resolution = (
                evaluation.resolution
                if query is not None and evaluation is not None
                else resolve_record(criterion, category.candidates, timing_methods(kind))
            )
            if not resolution and not include_empty:
                continue
            periods: tuple[HolderHistoryEntry, ...] = ()
            history_complete = False
            if history and evidence is not None:
                chronology = DoorHolderHistory.reconstruct(evidence.evaluation)
                periods, history_complete = chronology.periods, chronology.complete
            elif history:
                periods = reconstruct_history(criterion, timing_methods(kind), category.candidates)
                history_complete = all(candidate.completion_at is not None for candidate in category.candidates)
            records.append(
                ComputedRecordResult(
                    criterion=criterion,
                    version_id=version_id,
                    category=category,
                    title=self._formatter.format_record(criterion, category.category_text),
                    resolution=resolution,
                    history=periods,
                    history_complete=history_complete,
                    door_evidence=evidence,
                )
            )
        return records

    def format_record_titles(self, category: CategoryCandidates) -> dict[RecordCriterion, FormattedTitle]:
        """Format a record name for each criterion in this category."""
        return {
            criterion: self._formatter.format_record(criterion, category.category_text)
            for criterion in record_criteria(category.identity.kind)
        }
