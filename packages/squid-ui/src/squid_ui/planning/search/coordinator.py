"""Bounded composition search over representations and stable legal page partitions.

The queue retains partial assignments and exact partition states. Intrinsic offer
failures and hard page bounds guide the search before contextual evaluation. An assignment
can be skipped when a certified family beats even its best possible quality:
zero shortfalls and no page turns. Feasible families with satisfied soft goals
also need no partition refinements, which necessarily add page turns.
Opaque payloads and scalar resource envelopes never establish dominance.
"""

from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from enum import Enum, auto
from heapq import heappop, heappush
from itertools import count

from squid_ui.errors import LayoutInvariantError, LayoutSearchExhaustedError
from squid_ui.planning.allocation import AllocationSnapshot, PageFamily
from squid_ui.planning.allocation_frontier import AllocationFrontier
from squid_ui.planning.allocation_policy import (
    AllocationQuality,
    RegionPolicy,
    SearchCompletion,
    SearchDiagnostics,
)
from squid_ui.planning.certification import FamilyCertifier, FamilyRejection
from squid_ui.planning.composition import (
    BuiltComposition,
    CandidateViolation,
    CapacityExceeded,
    CertificateScope,
    OccurrenceId,
    PlanningContext,
    SemanticOccurrence,
    SeparableRegionRules,
    TargetRules,
    TextFlowRules,
    UnsupportedCapability,
)
from squid_ui.planning.errors import (
    CompositionInfeasibleError,
    CompositionSearchExhaustedError,
    CompositionUnsupportedError,
)
from squid_ui.planning.search.offers import AssignmentTask, OfferExplorer, Pending
from squid_ui.planning.search.page_flow import PageFlow
from squid_ui.planning.search.partitions import PartitionExplorer, PartitionTask
from squid_ui.planning.search.region_packing import NotSeparableError, OnlyShortPagesError, RegionPacker
from squid_ui.planning.search.text_flow import TextFlow


@dataclass(frozen=True, slots=True)
class CompositionSearchResult[OutputT]:
    allocation: AllocationSnapshot[OutputT]
    diagnostics: SearchDiagnostics
    nondominated: tuple[AllocationQuality, ...]


class PackingOutcome(Enum):
    """What measuring an assignment's pages settled about its cuts."""

    BEST = auto()
    IMPOSSIBLE = auto()
    UNDECIDED = auto()


class _CompositionSearch[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT, OutputT]:
    """Schedule one composition search across offer, partition, and certification work.

    The queue holds two kinds of task. An `AssignmentTask` chooses one offer per occurrence, depth first;
    once every occurrence has an offer, it becomes `PartitionTask` tasks that try region page cuts.
    Certifying a partition evaluates every page combination and retains the allocation if no retained
    allocation dominates it. Probe tasks only change the order of work: every legal choice and cut is
    still queued, so the result does not depend on the probes.
    """

    def __init__(
        self,
        root: SemanticOccurrence[RenderTargetT],
        rules: TargetRules[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT],
        context: PlanningContext,
        *,
        finalize: Callable[[BuiltComposition[ResourceT, BodyT, PreparationT], PlanningContext], OutputT],
        selections: Mapping[OccurrenceId, str] | None,
        policies: Mapping[OccurrenceId, RegionPolicy] | None,
        partitions: Mapping[OccurrenceId, tuple[int, ...]] | None,
        excluded: tuple[tuple[tuple[OccurrenceId, str], ...], ...],
    ) -> None:
        self.rules = rules
        self.root = root
        self.context = context
        self.selected = selections or {}
        self.policy = policies or {}
        self.serials = count()
        self.queue: list[
            tuple[
                int,
                tuple[tuple[int, int], ...],
                int,
                int,
                int,
                AssignmentTask[RenderTargetT, PayloadT] | PartitionTask[RenderTargetT, PayloadT],
            ]
        ] = []
        self.frontier = AllocationFrontier[RenderTargetT, PayloadT, OutputT](context, self.policy)
        self.certifier = FamilyCertifier(rules, context, self.policy, finalize)
        self.unsupported: set[OccurrenceId] = set()
        self.violations: list[CandidateViolation] = []
        self.offers = OfferExplorer(root, rules, context, self.selected, self.violations, self.unsupported, excluded)
        self.partitions = PartitionExplorer(
            root,
            context,
            self.selected,
            self.policy,
            partitions or {},
            self.violations,
            rules if isinstance(rules, TextFlowRules) else None,
        )
        self.text_flow_widths: tuple[int, ...] = ()
        self.packed: set[int] = set()
        """Assignments whose one region has been filled page by page."""
        self.generated = 0
        self.initial_evaluations = self.context.work.target_evaluations
        self.exhausted = False
        self.unavoidable_overflow: tuple[CapacityExceeded, ...] = ()
        self.preferred = False
        """A layout with every first choice was certified, and no caller constraint can outrank that."""

    def run(self) -> CompositionSearchResult[OutputT]:
        tried_flow = False
        satisfied_turns: dict[int, int] = {}
        try:
            self._push(AssignmentTask(Pending((self.root,))))
            while self.queue:
                self.context.work.consume()
                order, ranks, turns, _, _, task = heappop(self.queue)
                if self.preferred and order == 1 and ranks:
                    # Every task left also gives up some first choice, which outweighs losses, breaks and turns.
                    break
                if isinstance(task, AssignmentTask):
                    advanced = self.offers.advance_forced(task)
                    if isinstance(advanced, AssignmentTask):
                        self._enqueue(self.offers.branch(advanced))
                    else:
                        self._enqueue(
                            self.partitions.seed(advanced, self.frontier.qualities(), repair=task.repair is not None)
                        )
                    continue
                # Cuts only add turns. Once this assignment meets every goal, a
                # partition with more turns cannot win, even with perfect breaks.
                best = satisfied_turns.get(task.assignment)
                if best is not None and turns > best:
                    continue
                can_split = best is None or turns < best
                impossible = False
                if (oversized := self.partitions.oversized_page(task)) is not None:
                    if can_split:
                        if (ideal := self.partitions.preferred_partition(task, oversized)) is not None:
                            self.generated += 1
                            _, satisfied = self._certify(ideal)
                            if self.unavoidable_overflow:
                                break
                            if satisfied:
                                satisfied_turns[task.assignment] = len(ideal.cuts[0]) - 1
                                continue
                        packing = self._pack_pages(task)
                        if packing is PackingOutcome.UNDECIDED:
                            self._enqueue(self.partitions.refine_oversized(task, oversized))
                        else:
                            satisfied_turns[task.assignment] = -1
                        impossible = packing is PackingOutcome.IMPOSSIBLE
                    if not impossible:
                        continue
                    # Certify the page anyway, to report why it fails and to try other presentations.
                    can_split = False
                if task.expand_only:
                    if can_split:
                        self._enqueue(self.partitions.expand(task))
                    continue
                rejection, satisfied = self._certify(task)
                if self.unavoidable_overflow:
                    break
                if rejection is not None and not tried_flow:
                    tried_flow = True
                    if self._solve_text_flow(task):
                        break
                    self._enqueue(self.offers.delivered_probe(task.choices))
                if not satisfied and can_split:
                    packing = self._pack_pages(task)
                    if packing is not PackingOutcome.UNDECIDED:
                        # No remaining cut of this assignment fits, or all have more turns or emptier early pages.
                        satisfied_turns[task.assignment] = -1
                        can_split = False
                    if packing is PackingOutcome.BEST:
                        continue
                if rejection is not None and (task.repair or not self.offers.repair_started):
                    self._enqueue(self.offers.repair(task.choices))
                if satisfied:
                    if task.regions:
                        satisfied_turns[task.assignment] = turns
                    continue
                if rejection is not None and not self.offers.degradation_probed:
                    self._enqueue(self.offers.degradation_probes(task.choices, has_regions=bool(task.regions)))
                if not can_split:
                    continue
                if task.probe:
                    violations = rejection.violations if rejection is not None else ()
                    self._enqueue(self.partitions.refine_probe(task, violations))
                else:
                    self._enqueue(self.partitions.expand(task))
        except LayoutSearchExhaustedError:
            self.exhausted = True
        return self._result()

    def _solve_text_flow(self, task: PartitionTask[RenderTargetT, PayloadT]) -> bool:
        """After a failed first fit, try merging independent choices within the remaining budget."""
        if (
            task.regions
            or self.selected
            or self.policy
            or self.partitions.fixed_cuts
            or self.offers.excluded
            or not isinstance(self.rules, TextFlowRules)
            or sum(offer.preference_priority is not None for offer, _ in task.choices) < 2
        ):
            return False
        # Leave room for ordinary probes if a branch is opaque or the frontier grows too large.
        try:
            with self.context.work.allowance(self.context.work.remaining // 2):
                flow = TextFlow[RenderTargetT, PayloadT](self.rules, self.offers.discover, self.context)
                solutions = flow.solve(self.root)
        except LayoutSearchExhaustedError:
            return False
        if solutions is None:
            return False
        self.generated += solutions.generated
        self.text_flow_widths = solutions.widths
        for choices in solutions.assignments:
            for partition in self.partitions.seed(choices, (), repair=False):
                rejection, _ = self._certify(partition)
                if rejection is not None:
                    message = "additive text measurements admitted a layout rejected by the target"
                    raise LayoutInvariantError(message)
        return True

    def _pack_pages(self, task: PartitionTask[RenderTargetT, PayloadT]) -> PackingOutcome:
        """Choose pages by measuring them, once per assignment.

        A packing that is not proven best is still retained, and ordinary cuts can improve on it.
        """
        if (
            task.assignment in self.packed
            or not any(len(node.legal_ends) > 1 for node in task.regions)
            or self.policy
            or self.partitions.fixed_cuts
        ):
            return PackingOutcome.UNDECIDED
        if any(
            (region := node.candidate.offer.region) is None or not region.chrome.counts_only for node in task.regions
        ):
            return PackingOutcome.UNDECIDED
        self.packed.add(task.assignment)
        if len(task.regions) > 1 or self.context.certificate_scope is CertificateScope.VIEW:
            return self._pack_regions(task)
        # Leave room for ordinary cuts in case no page can hold some unit.
        try:
            with self.context.work.allowance(self.context.work.remaining // 2):
                packing = PageFlow(task, self.certifier, self.context).pack()
        except LayoutSearchExhaustedError:
            return PackingOutcome.UNDECIDED
        if packing is None:
            return PackingOutcome.UNDECIDED
        self.generated += 1
        rejection, satisfied = self._certify(replace(task, cuts=(packing.cuts,), probe=False))
        best = rejection is None and satisfied and packing.fewest
        return PackingOutcome.BEST if best else PackingOutcome.UNDECIDED

    def _pack_regions(self, task: PartitionTask[RenderTargetT, PayloadT]) -> PackingOutcome:
        """Choose the pages of all regions together, if the target promises that their costs add up."""
        if not isinstance(self.rules, SeparableRegionRules):
            return PackingOutcome.UNDECIDED
        # Leave room for ordinary cuts in case the regions turn out not to be separable.
        try:
            with self.context.work.allowance(self.context.work.remaining // 2):
                packer = RegionPacker(task, self.certifier, self.rules)
                try:
                    cuts = packer.pack()
                except OnlyShortPagesError:
                    # Retain a layout that fits, and leave ordinary cuts to find better breaks.
                    packer.allow_short_pages()
                    cuts = packer.pack()
        except LayoutSearchExhaustedError, NotSeparableError:
            return PackingOutcome.UNDECIDED
        if cuts is None:
            return PackingOutcome.IMPOSSIBLE
        self.generated += 1
        rejection, satisfied = self._certify(replace(task, cuts=cuts, probe=False))
        return PackingOutcome.BEST if rejection is None and satisfied else PackingOutcome.UNDECIDED

    def _enqueue(
        self,
        tasks: Iterator[AssignmentTask[RenderTargetT, PayloadT] | PartitionTask[RenderTargetT, PayloadT]],
    ) -> None:
        for task in tasks:
            self._push(task)

    def _push(
        self,
        task: AssignmentTask[RenderTargetT, PayloadT] | PartitionTask[RenderTargetT, PayloadT],
    ) -> None:
        if isinstance(task, AssignmentTask):
            self.context.work.consume()
            depth = len(task.history)
            ranks = task.ranks
        else:
            depth = len(task.choices)
            self.context.work.consume(1 + depth)
            if not self.partitions.mark_seen(task):
                return
            counts = Counter(rank for _, rank in task.choices if rank)
            ranks = tuple(sorted(counts.items(), reverse=True))
        self.generated += 1
        turns = sum(len(cuts) - 1 for cuts in task.cuts) if isinstance(task, PartitionTask) else 0
        probe = task.probe
        # Finish a probe before discovering every other probe's large offer ladder.
        # Candidate quality still compares the original preferences after certification.
        heappush(
            self.queue,
            (
                -1 if probe and task.repair else 0 if probe else 1,
                () if probe else ranks,
                turns,
                -depth,
                next(self.serials),
                task,
            ),
        )

    def _certify(self, task: PartitionTask[RenderTargetT, PayloadT]) -> tuple[FamilyRejection | None, bool]:
        """Certify a partition and retain its measured result when feasible."""
        self.context.work.consume()
        family = PageFamily.from_cuts(task.candidate, task.regions, task.cuts, self.context)
        region_map = {node.candidate.offer.occurrence.identity: node for node in task.regions}
        certificate = self.certifier.certify(family, region_map)
        if isinstance(certificate, FamilyRejection):
            self.violations.extend(certificate.violations)
            self.unsupported.update(
                violation.occurrence
                for violation in certificate.violations
                if isinstance(violation, UnsupportedCapability)
            )
            self.unavoidable_overflow = self.offers.check_root_bound(certificate.violations)
            return certificate, False
        satisfied = self.frontier.consider(family, task.choices, region_map, certificate)
        if not (self.selected or self.policy or self.partitions.fixed_cuts):
            self.preferred |= not any(rank for _, rank in task.choices)
        return None, satisfied

    def _result(self) -> CompositionSearchResult[OutputT]:
        """Return the best retained allocation, or raise why the search found none."""

        exhausted = (self.exhausted or self.offers.exhausted) and not self.unavoidable_overflow
        # A pruned offer can prevent discovery of later
        # occurrences. The infeasibility is known even if option validation is incomplete.
        if (
            not exhausted
            and not self.unavoidable_overflow
            and (self.frontier.has_result or not self.offers.pruned)
            and (
                self.selected.keys() - self.offers.seen_occurrences
                or (self.policy.keys() | self.partitions.fixed_cuts.keys()) - self.partitions.seen_regions
            )
        ):
            message = "composition search options contain unknown occurrences"
            raise LayoutInvariantError(message)
        completion = (
            SearchCompletion.EXHAUSTED
            if exhausted
            else SearchCompletion.UNSUPPORTED
            if self.unsupported and not self.unavoidable_overflow
            else SearchCompletion.COMPLETE
        )
        diagnostics = SearchDiagnostics(
            completion,
            completion == SearchCompletion.COMPLETE,
            self.context.work.spent,
            self.context.work.limit,
            self.generated,
            self.context.work.target_evaluations - self.initial_evaluations,
            self.certifier.certified_combinations,
            tuple(self.violations),
            tuple(sorted(self.unsupported, key=lambda identity: identity.path)),
            self.unavoidable_overflow,
            self.text_flow_widths,
        )
        if not self.frontier.has_result:
            if exhausted:
                raise CompositionSearchExhaustedError(diagnostics)
            if self.unsupported and not self.unavoidable_overflow:
                raise CompositionUnsupportedError(diagnostics)
            raise CompositionInfeasibleError(diagnostics)
        allocation, qualities = self.frontier.best()
        return CompositionSearchResult(allocation, diagnostics, qualities)


def search_composition[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT, OutputT](
    root: SemanticOccurrence[RenderTargetT],
    rules: TargetRules[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT],
    context: PlanningContext,
    *,
    finalize: Callable[[BuiltComposition[ResourceT, BodyT, PreparationT], PlanningContext], OutputT],
    selections: Mapping[OccurrenceId, str] | None = None,
    policies: Mapping[OccurrenceId, RegionPolicy] | None = None,
    partitions: Mapping[OccurrenceId, tuple[int, ...]] | None = None,
    excluded: tuple[tuple[tuple[OccurrenceId, str], ...], ...] = (),
) -> CompositionSearchResult[OutputT]:
    """Certify a nondominated allocation without publishing bindings or state.

    Fixed selections/partitions constrain the domain for reproducible tests. The
    finalizer runs within the allowance, before an allocation can become an
    incumbent. All reachable outputs are built, so selection and bounded search
    are independent of the requested cursor. Only terminal status is added after
    exhaustion.
    """
    return _CompositionSearch(
        root,
        rules,
        context,
        finalize=finalize,
        selections=selections,
        policies=policies,
        partitions=partitions,
        excluded=excluded,
    ).run()
