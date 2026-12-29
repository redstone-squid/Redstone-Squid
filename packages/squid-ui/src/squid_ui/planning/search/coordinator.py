"""Bounded composition search over representations and stable legal page partitions.

The queue retains partial assignments and exact partition states. Intrinsic offer
failures and hard page bounds guide the search before contextual evaluation. An assignment
can be skipped when a certified family beats even its best possible quality:
zero shortfalls and no page turns. Feasible families with satisfied soft goals
also need no partition refinements, which necessarily add page turns.
Opaque payloads and scalar resource envelopes never establish dominance.
"""

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from heapq import heappop, heappush
from itertools import count

from squid_ui.errors import LayoutInvariantError, LayoutSearchExhaustedError
from squid_ui.paths import sort_key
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
    RealizationOffer,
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
from squid_ui.planning.search.descent import Descent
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


_PROOF_WORK = 50_000
"""Work spent looking for something better than a good layout, about a tenth of a second."""


def _given_up(choices: Iterable[tuple[object, int]]) -> tuple[tuple[int, int], ...]:
    """Count the choices at each rank after the first, worst first."""
    return tuple(sorted(Counter(rank for _, rank in choices if rank).items(), reverse=True))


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
        self.assigned: set[tuple[tuple[OccurrenceId, str], ...]] = set()
        self.turn_limits: dict[int, int] = {}
        """The page turns that an assignment's remaining partitions must not exceed. -1 rules them all out."""
        self.packed: set[int] = set()
        """Assignments whose pages have been filled by measuring them."""
        self.generated = 0
        self.initial_evaluations = self.context.work.target_evaluations
        self.exhausted = False
        self.unavoidable_overflow: tuple[CapacityExceeded, ...] = ()
        self.proof_limit: int | None = None
        """When to settle for the layout that `Descent` found instead of proving that none is better."""
        self.preferred: tuple[tuple[int, int], ...] | None = None
        """What a certified layout gives up although every choice in it is the best one allowed.

        None until there is one, or when a caller's constraint could outrank it.
        """

    def run(self) -> CompositionSearchResult[OutputT]:
        tried_flow = False
        try:
            self._push(AssignmentTask(Pending((self.root,))))
            while self.queue:
                self.context.work.consume()
                if self.proof_limit is not None and self.context.work.spent > self.proof_limit:
                    self.exhausted = True
                    break
                order, ranks, turns, _, _, task = heappop(self.queue)
                if self.preferred is not None and order == 1 and ranks > self.preferred:
                    # Every task left gives up more, which outweighs losses, breaks and turns.
                    break
                if isinstance(task, AssignmentTask):
                    advanced = self.offers.advance_forced(task)
                    if isinstance(advanced, AssignmentTask):
                        self._enqueue(self.offers.branch(advanced))
                    elif self._mark_assigned(advanced) or task.repair is not None:
                        # A repair continues from an assignment even if another probe already rejected it.
                        self._enqueue(
                            self.partitions.seed(advanced, self.frontier.qualities(), repair=task.repair is not None)
                        )
                    continue
                # Cuts only add turns. Once this assignment meets every goal, a
                # partition with more turns cannot win, even with perfect breaks.
                if turns > self.turn_limits.get(task.assignment, turns):
                    continue
                can_split = self._can_split(task, turns)
                if (oversized := self.partitions.oversized_page(task)) is not None:
                    if not can_split:
                        continue
                    if (ideal := self.partitions.preferred_partition(task, oversized)) is not None:
                        self.generated += 1
                        _, satisfied = self._certify(ideal)
                        if self.unavoidable_overflow:
                            break
                        if satisfied:
                            self.turn_limits[task.assignment] = len(ideal.cuts[0]) - 1
                            continue
                    if self._pack_pages(task):
                        continue
                    if can_split := self._can_split(task, turns):
                        self._enqueue(self.partitions.refine_oversized(task, oversized))
                        continue
                    # No cuts fit. Certifying this one records the reason and leads to other forms.
                if task.expand_only:
                    if can_split:
                        self._enqueue(self.partitions.expand(task))
                    continue
                rejection, satisfied = self._certify(task)
                if self.unavoidable_overflow:
                    break
                if rejection is not None and not tried_flow:
                    tried_flow = True
                    if self._descend(task):
                        self.proof_limit = self.context.work.spent + _PROOF_WORK
                    if self._solve_text_flow(task):
                        break
                    self._enqueue(self.offers.delivered_probe(task.choices))
                if not satisfied and can_split:
                    if self._pack_pages(task):
                        continue
                    can_split = self._can_split(task, turns)
                if rejection is not None and (task.repair or not self.offers.repair_started):
                    self._enqueue(self.offers.repair(task.choices))
                if satisfied:
                    if task.regions:
                        self.turn_limits[task.assignment] = turns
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

    def _descend(self, task: PartitionTask[RenderTargetT, PayloadT]) -> bool:
        """After a failed first fit, retain a good layout before spending work on finding the best one."""
        if task.regions or self.selected or self.policy or self.partitions.fixed_cuts or self.offers.excluded:
            return False

        def fits(choices: tuple[tuple[RealizationOffer[RenderTargetT, PayloadT], int], ...]) -> bool:
            self.generated += 1
            partitions = tuple(self.partitions.seed(choices, (), repair=True))
            return bool(partitions) and all(self._certify(partition)[0] is None for partition in partitions)

        descent = Descent[RenderTargetT, PayloadT](self.root, fits, self.offers.discover, self.context)
        try:
            with self.context.work.allowance(self.context.work.remaining // 2):
                return descent.run()
        except LayoutSearchExhaustedError:
            return self.frontier.has_result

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
            half = self.context.work.remaining // 2
            with self.context.work.allowance(half if self.proof_limit is None else min(half, _PROOF_WORK)):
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

    def _mark_assigned(self, choices: tuple[tuple[RealizationOffer[RenderTargetT, PayloadT], int], ...]) -> bool:
        """Record a complete assignment, returning False if a probe already reached it."""
        key = tuple((offer.occurrence.identity, offer.key) for offer, _ in choices)
        self.context.work.consume(len(key))
        if key in self.assigned:
            return False
        self.assigned.add(key)
        return True

    def _can_split(self, task: PartitionTask[RenderTargetT, PayloadT], turns: int) -> bool:
        limit = self.turn_limits.get(task.assignment)
        return limit is None or turns < limit

    def _pack_pages(self, task: PartitionTask[RenderTargetT, PayloadT]) -> bool:
        """Fill pages by measuring them, once per assignment.

        Return whether the packing is this assignment's best partition. One that is not proven
        best is still retained, and ordinary cuts can improve on it. The assignment's other
        partitions are ruled out once the packing is best or no cuts can fit.
        """
        if (
            task.assignment in self.packed
            or not any(len(node.legal_ends) > 1 for node in task.regions)
            or self.policy
            or self.partitions.fixed_cuts
            or any(
                (region := node.candidate.offer.region) is None or not region.chrome.counts_only
                for node in task.regions
            )
        ):
            return False
        self.packed.add(task.assignment)
        # Leave room for ordinary cuts in case neither the packing nor its failure is conclusive.
        try:
            packing = (
                self._share_pages(task)
                if len(task.regions) > 1 or self.context.certificate_scope is CertificateScope.VIEW
                else self._fill_pages(task)
            )
        except LayoutSearchExhaustedError:
            return False
        if packing is None:
            return False
        cuts, fewest = packing
        self.generated += 1
        rejection, satisfied = self._certify(replace(task, cuts=cuts, probe=False))
        best = rejection is None and satisfied and fewest
        if best:
            # Every remaining cut has more turns or emptier early pages.
            self.turn_limits[task.assignment] = -1
        return best

    def _fill_pages(
        self, task: PartitionTask[RenderTargetT, PayloadT]
    ) -> tuple[tuple[tuple[int, ...], ...], bool] | None:
        """Return one region's cuts, and whether they use the fewest pages."""
        flow = PageFlow(task, self.certifier, self.context)
        with self.context.work.allowance(self.context.work.remaining // 2):
            packing = flow.pack()
        if packing is not None:
            return (packing.cuts,), packing.fewest
        with self.context.work.allowance(self.context.work.remaining // 8):
            if flow.impossible():
                self.turn_limits[task.assignment] = -1
        return None

    def _share_pages(
        self, task: PartitionTask[RenderTargetT, PayloadT]
    ) -> tuple[tuple[tuple[int, ...], ...], bool] | None:
        """Return all regions' cuts and whether they are the best, if the target promises that their costs add up."""
        if not isinstance(self.rules, SeparableRegionRules):
            return None
        best = True
        try:
            packer = RegionPacker(task, self.certifier, self.rules)
            try:
                with self.context.work.allowance(self.context.work.remaining // 2):
                    try:
                        cuts = packer.pack()
                    except OnlyShortPagesError:
                        # Retain a layout that fits, and leave ordinary cuts to find better breaks.
                        best = False
                        packer.allow_short_pages()
                        cuts = packer.pack()
            except LayoutSearchExhaustedError:
                # Long content has too many ways to share the message. Any layout is better than none.
                even = packer.split_evenly()
                return None if even is None else (even, False)
        except NotSeparableError:
            return None
        if cuts is None:
            self.turn_limits[task.assignment] = -1
            return None
        return cuts, best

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
            ranks = _given_up(task.choices)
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
            first = self.offers.first_ranks
            if all(rank == first.get(offer.occurrence.identity, 0) for offer, rank in task.choices):
                self.preferred = _given_up(task.choices)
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
            tuple(sorted(self.unsupported, key=lambda identity: sort_key(identity.path))),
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
