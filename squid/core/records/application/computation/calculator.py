"""Rank a category with the same rules in workers and offline comparisons."""

from collections.abc import Iterator
from dataclasses import replace

from squid.core.builds.domain.models import BuildKind
from squid.core.records.application.computation.frontier import compute_frontier_record
from squid.core.records.application.computation.planning import EditionRecordPlan, RecordPlanner, ReleaseGroup
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.results import (
    CategoryCandidates,
    ComputedRecordResult,
)
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.doors.categories import door_category_lookup
from squid.core.records.application.doors.live import (
    DoorComparison,
    evaluate_door_record,
    resolve_door_configurations,
)
from squid.core.records.application.history import DoorHolderHistory, reconstruct_history
from squid.core.records.domain import FormattedTitle, RecordCriterion, RulesTitleFormatter, TitleFormatter
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.frontier import HolderPeriod
from squid.core.records.domain.ranking import resolve_record
from squid.core.records.domain.rules import timing_methods


class RecordCalculator:
    def __init__(self, formatter: TitleFormatter | None = None, category_limit: int = 8) -> None:
        self._formatter = formatter or RulesTitleFormatter()
        self.planner = RecordPlanner(self._formatter, category_limit)

    def rank(
        self, plan: EditionRecordPlan, *, only: RecordCriterion | None = None, history: bool = True
    ) -> Iterator[tuple[tuple[ReleaseGroup, ...], CategoryIdentity, list[ComputedRecordResult]]]:
        """Resolve the plan's categories. Each result holds for all of the release groups it comes with."""
        base: CategoryIdentity | None = None
        # Restrictions often leave the same builds, which then rank the same.
        ranked: dict[tuple[object, ...], list[ComputedRecordResult]] = {}
        for contest in plan.contests(max_size=self.planner.category_limit):
            record_rebuild_checkpoint("ranking categories")
            identity = contest.members.identity
            if base is None or identity.without_restrictions() != base:
                base = identity.without_restrictions()
                ranked.clear()
            category = self.planner.make_category(
                contest.members, requested=identity in plan.builds.requested.get(base, ())
            )
            key = category.criteria, *(build.candidate.build_id for build in category.builds)
            if key in ranked:
                results = [
                    replace(
                        result,
                        category=category,
                        title=self._formatter.format_record(result.criterion, category.category_text),
                    )
                    for result in ranked[key]
                ]
            else:
                results = ranked[key] = self.resolve_category(plan.snapshot, None, category, only=only, history=history)
            yield tuple(contest.release_groups), identity, results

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
        methods = timing_methods(kind)
        sources = category.builds
        scaled = any(source.formulas is not None for source in sources)
        evaluation: DoorComparison | None = None
        records: list[ComputedRecordResult] = []
        for criterion in category.criteria:
            if only is not None and criterion is not only:
                continue
            door = None
            query = door_category_lookup(category.identity, criterion=criterion, version_id=version_id)
            if query is not None:
                evaluation = (
                    evaluate_door_record(query, sources, evaluated_at=snapshot.captured_at)
                    if evaluation is None
                    else resolve_door_configurations(
                        query, evaluation.configurations, evaluated_at=evaluation.evaluated_at
                    )
                )
                if scaled or criterion is RecordCriterion.FRONTIER:
                    door = evaluation
            if criterion is RecordCriterion.FRONTIER:
                if kind is not BuildKind.FLYING_MACHINE and (
                    not category.dimensions or (kind is BuildKind.DOOR and door is None)
                ):
                    continue
                record = compute_frontier_record(category, version_id, self._formatter, door, methods, history=history)
                if record.ranking or include_empty:
                    records.append(record)
                continue
            ranking = (
                evaluation.ranking
                if query is not None and evaluation is not None
                else resolve_record(criterion, category.candidates, methods)
            )
            if not ranking and not include_empty:
                continue
            periods: tuple[HolderPeriod, ...] = ()
            history_complete = False
            if history and door is not None:
                chronology = DoorHolderHistory.reconstruct(door)
                periods, history_complete = chronology.periods, chronology.complete
            elif history:
                periods = reconstruct_history(criterion, methods, category.candidates)
                history_complete = all(candidate.completion_at is not None for candidate in category.candidates)
            records.append(
                ComputedRecordResult(
                    criterion=criterion,
                    version_id=version_id,
                    category=category,
                    title=self._formatter.format_record(criterion, category.category_text),
                    ranking=ranking,
                    history=periods,
                    history_complete=history_complete,
                    door=door,
                )
            )
        return records

    def format_record_titles(self, category: CategoryCandidates) -> dict[RecordCriterion, FormattedTitle]:
        """Format a record name for each criterion in this category."""
        return {
            criterion: self._formatter.format_record(criterion, category.category_text)
            for criterion in category.criteria
        }
