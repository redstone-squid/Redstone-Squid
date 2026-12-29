"""Generate legal page cuts for complete representation assignments.

One explorer belongs to one composition search. It constructs the candidate tree,
tracks the regions reached by assignments, and yields initial and refined
partition tasks. The coordinator decides when to certify or enqueue them.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from itertools import count, pairwise
from math import ceil

from squid_ui.errors import LayoutInvariantError
from squid_ui.planning.allocation_frontier import preference_tree
from squid_ui.planning.allocation_policy import AllocationQuality, RegionPolicy, compare_quality
from squid_ui.planning.composition import (
    CandidateComposition,
    CandidateViolation,
    CapacityExceeded,
    CertificateScope,
    ConstraintViolation,
    LocalCapacityExceeded,
    OccurrenceId,
    Placement,
    PlanningContext,
    RealizationOffer,
    SemanticOccurrence,
    TextFlowRules,
)
from squid_ui.planning.fragments import FragmentTree, fragment_tree
from squid_ui.planning.pagination.cursors import CursorCoordinator, MaterializedCursorRequest
from squid_ui.planning.resources import EMPTY_COST, ResourceCost, ResourceIdentity
from squid_ui.target_types import Axis


@dataclass(frozen=True, slots=True)
class OversizedPage:
    region: int
    start: int
    end: int
    last_cut: int
    limit: str
    used: int
    capacity: int


@dataclass(frozen=True, slots=True)
class PartitionTask[RenderTargetT, PayloadT]:
    assignment: int
    candidate: CandidateComposition[RenderTargetT, PayloadT]
    choices: tuple[tuple[RealizationOffer[RenderTargetT, PayloadT], int], ...]
    regions: tuple[FragmentTree[RenderTargetT, PayloadT], ...]
    cuts: tuple[tuple[int, ...], ...]
    probe: bool = False
    expand_only: bool = False
    repair: bool = False
    repeated_text: int = 0


class PartitionExplorer[RenderTargetT, PayloadT]:
    """Yield partition tasks without owning the queue or certifying pages."""

    def __init__(
        self,
        root: SemanticOccurrence[RenderTargetT],
        context: PlanningContext,
        selections: Mapping[OccurrenceId, str],
        policies: Mapping[OccurrenceId, RegionPolicy],
        fixed_cuts: Mapping[OccurrenceId, tuple[int, ...]],
        violations: list[CandidateViolation],
        text_rules: TextFlowRules[RenderTargetT, PayloadT] | None,
    ) -> None:
        self.root = root
        self.context = context
        self.selected = selections
        self.policy = policies
        self.fixed_cuts = fixed_cuts
        self.violations = violations
        self.text_rules = text_rules
        self.seen_regions: set[OccurrenceId] = set()
        self.seen_partitions: set[tuple[int, tuple[tuple[int, ...], ...], bool]] = set()
        self.assignment_ids = count()

    def mark_seen(self, task: PartitionTask[RenderTargetT, PayloadT]) -> bool:
        """Reserve a partition state once, including deferred expansion tasks."""
        identity = (task.assignment, task.cuts, task.expand_only)
        if identity in self.seen_partitions:
            return False
        self.seen_partitions.add(identity)
        return True

    def _candidate(
        self,
        occurrence: SemanticOccurrence[RenderTargetT],
        choices: Mapping[OccurrenceId, RealizationOffer[RenderTargetT, PayloadT]],
    ) -> CandidateComposition[RenderTargetT, PayloadT]:
        self.context.work.consume()
        offer = choices[occurrence.identity]
        return CandidateComposition(offer, tuple(self._candidate(child, choices) for child in offer.children))

    def _inspect_tree(
        self, root: FragmentTree[RenderTargetT, PayloadT]
    ) -> tuple[tuple[FragmentTree[RenderTargetT, PayloadT], ...], ResourceCost]:
        """Find regions and count atomic costs that every partition must pay."""
        found: list[FragmentTree[RenderTargetT, PayloadT]] = []
        costs: dict[Axis, int] = {}
        shared: dict[tuple[ResourceIdentity, Axis], int] = {}
        pending = [(root, True)]
        while pending:
            self.context.work.consume()
            part, always_visible = pending.pop()
            offer = part.candidate.offer
            if always_visible and (atom := offer.atomic) is not None:
                self.context.work.consume(len(atom.cost.values) + len(atom.shared_costs))
                for axis, used in atom.cost.values.items():
                    costs[axis] = costs.get(axis, 0) + used
                for resource, cost in atom.shared_costs.items():
                    self.context.work.consume(len(cost.values))
                    for axis, used in cost.values.items():
                        key = (resource, axis)
                        shared[key] = max(shared.get(key, 0), used)
            if offer.region is not None:
                found.append(part)
                # Descendants can land on different pages. Only explicitly
                # repeated region chrome is guaranteed to stay visible.
                pending.extend(
                    (
                        child,
                        always_visible
                        and child.candidate.offer.occurrence.placement in (Placement.HEADER, Placement.FOOTER),
                    )
                    for child in reversed(part.children)
                )
            else:
                pending.extend((child, always_visible) for child in reversed(part.children))
        for (_, axis), used in shared.items():
            costs[axis] = costs.get(axis, 0) + used
        return tuple(found), ResourceCost(costs) if costs else EMPTY_COST

    def _keep_delivered(
        self, node: FragmentTree[RenderTargetT, PayloadT]
    ) -> FragmentTree[RenderTargetT, PayloadT] | None:
        """Keep the ends of the delivered pages before the one to show, which must start where they stopped.

        Returns None if this form of the content cannot end pages there.
        """
        offer = node.candidate.offer
        contract = offer.region
        assert contract is not None
        key = contract.cursor_key or contract.key
        delivered = self.context.delivered_cuts.get(key, ())
        # Another form of the same content can have other units, whose ends mean something else.
        if not delivered or delivered[-1] != len(node.units):
            return node
        shown = CursorCoordinator(self.context.presentation, self.context.positions).grant(
            MaterializedCursorRequest(key, len(delivered), owner=contract.owner),
            page=self.context.page_overrides.get(offer.occurrence.identity),
        )
        ends = delivered[: shown.page]
        if not ends:
            return node
        if not set(ends) <= set(node.legal_ends):
            return None
        required = (*ends, *(end for end in contract.required_ends if end > ends[-1]))
        region = replace(contract, required_ends=required)
        return replace(node, candidate=replace(node.candidate, offer=replace(offer, region=region)), settled=ends)

    def expand(self, task: PartitionTask[RenderTargetT, PayloadT]) -> Iterator[PartitionTask[RenderTargetT, PayloadT]]:
        """Queue every partition that adds one more legal cut to one region."""
        for index, node in enumerate(task.regions):
            if node.candidate.offer.occurrence.identity in self.fixed_cuts:
                continue
            for end in node.legal_ends[:-1]:
                self.context.work.consume()
                if end not in task.cuts[index]:
                    changed = (*task.cuts[:index], tuple(sorted((*task.cuts[index], end))), *task.cuts[index + 1 :])
                    yield replace(task, cuts=changed, probe=False, expand_only=False)

    def oversized_page(self, task: PartitionTask[RenderTargetT, PayloadT]) -> OversizedPage | None:
        """Find the first page whose next refinement must insert a cut."""
        # A local certificate can skip offscreen pages, including nested regions.
        if self.context.certificate_scope is CertificateScope.VIEW:
            return None
        for index, (node, ends) in enumerate(zip(task.regions, task.cuts, strict=True)):
            contract = node.candidate.offer.region
            assert contract is not None
            units = contract.max_units
            weights = contract.weights
            capacity = self.context.capacities.get(weights.axis) if weights is not None else None
            if weights is not None and weights.axis == Axis.DISPLAY_TEXT:
                if capacity is not None:
                    capacity = max(0, capacity - task.repeated_text)
                if contract.chars is not None:
                    capacity = min(capacity, contract.chars) if capacity is not None else contract.chars
            if units is None and capacity is None:
                continue
            self.context.work.consume(len(ends))
            for start, end in pairwise((0, *ends)):
                if node.settled and end <= node.settled[-1]:
                    continue
                if units is not None and end - start > units:
                    return OversizedPage(index, start, end, start + units, "page.units", end - start, units)
                if weights is not None and capacity is not None:
                    used = weights.prefix[end] - weights.prefix[start] + weights.overhead
                    if used > capacity:
                        ceiling = weights.prefix[start] + capacity - weights.overhead
                        last_cut = bisect_right(weights.prefix, ceiling, lo=start + 1, hi=end) - 1
                        return OversizedPage(index, start, end, last_cut, f"page.{weights.axis}", used, capacity)
        return None

    def preferred_partition(
        self, task: PartitionTask[RenderTargetT, PayloadT], oversized: OversizedPage
    ) -> PartitionTask[RenderTargetT, PayloadT] | None:
        """Pack one region's pages front to back under a hard page bound.

        No legal first page can hold more, and the same holds for each
        remaining suffix, so this is the tie winner when certification also
        admits the other costs and goals.
        """
        if not task.probe or len(task.regions) != 1 or self.fixed_cuts:
            return None
        (node,) = task.regions
        contract = node.candidate.offer.region
        assert contract is not None
        self.context.work.consume(len(node.legal_ends))
        # A refinement can carry discretionary cuts. Only pack
        # from the original mandatory boundaries, one group at a time.
        required = set(task.cuts[0][:-1])
        if required and not required.issubset(contract.required_ends):
            return None
        weights = contract.weights
        prefix = weights.prefix if weights is not None else range(len(node.units) + 1)
        capacity = oversized.capacity - (weights.overhead if weights is not None else 0)
        if weights is not None and contract.max_units is not None:
            # The two independent limits need not force the same cuts.
            return None
        boundaries = (0, *node.legal_ends)
        cuts = [0]
        for start, end in pairwise(boundaries):
            if end not in node.settled and prefix[end] - prefix[start] > capacity:
                return None
            if start in required or prefix[end] - prefix[cuts[-1]] > capacity:
                cuts.append(start)
        cuts.append(boundaries[-1])
        return replace(task, cuts=(tuple(cuts[1:]),))

    def refine_oversized(
        self, task: PartitionTask[RenderTargetT, PayloadT], oversized: OversizedPage
    ) -> Iterator[PartitionTask[RenderTargetT, PayloadT]]:
        """Branch only on cuts that can help resolve the first hard page bound."""
        index, start, end = oversized.region, oversized.start, oversized.end
        node = task.regions[index]
        identity = node.candidate.offer.occurrence.identity
        self.context.work.consume(len(node.legal_ends))
        # Every feasible refinement has a first cut whose prefix fits.
        available = (
            [cut for cut in node.legal_ends if start < cut <= oversized.last_cut]
            if identity not in self.fixed_cuts
            else []
        )
        if not available:
            self.violations.append(LocalCapacityExceeded(identity, oversized.limit, oversized.used, oversized.capacity))
            return
        if task.probe and not task.expand_only:
            # Probe an even split over the minimum number of pages, then
            # explore other cuts if needed. No legal refinement is lost.
            assert node.candidate.offer.region is not None
            weights = node.candidate.offer.region.weights
            prefix = weights.prefix if weights is not None else range(end + 1)
            goal = prefix[start] + (prefix[end] - prefix[start]) / ceil(oversized.used / max(1, oversized.capacity))
            available = [min(available, key=lambda cut: (abs(prefix[cut] - goal), cut))]
            yield replace(task, probe=False, expand_only=True)
        for cut in available:
            ends = tuple(sorted((*task.cuts[index], cut)))
            yield replace(
                task,
                cuts=(*task.cuts[:index], ends, *task.cuts[index + 1 :]),
                expand_only=False,
            )

    def _repeated_text(self, task: PartitionTask[RenderTargetT, PayloadT]) -> int:
        """Text outside one paged leaf that the target charges on every page."""
        if self.text_rules is None or len(task.regions) != 1 or task.regions[0].children:
            return 0
        region = task.regions[0].candidate.offer.region
        assert region is not None
        if region.weights is None or region.weights.axis != Axis.DISPLAY_TEXT:
            return 0
        self.context.work.consume(len(task.choices))
        total = 0
        for offer, _ in task.choices:
            if offer.region is not None:
                continue
            cost = self.text_rules.text_flow_cost(offer, self.context)
            if cost is None:
                return 0
            total += cost[0]
        return total

    def seed(
        self,
        choices: tuple[tuple[RealizationOffer[RenderTargetT, PayloadT], int], ...],
        retained: tuple[AllocationQuality, ...],
        *,
        repair: bool,
    ) -> Iterator[PartitionTask[RenderTargetT, PayloadT]]:
        """Turn a complete assignment into partition probes, starting from each region's required cuts."""
        self.context.work.consume(len(choices))
        selected = {offer.occurrence.identity: offer for offer, _ in choices}
        if self.selected.keys() - selected.keys():
            return
        candidate = self._candidate(self.root, selected)
        # Fragment contracts need validation even when no region consumes their units.
        regions = ()
        minimum = EMPTY_COST
        if any(
            offer.region is not None or offer.atomic is not None or offer.fragments is not None
            for offer in selected.values()
        ):
            regions, minimum = self._inspect_tree(fragment_tree(candidate, self.context))
            kept: list[FragmentTree[RenderTargetT, PayloadT]] = []
            for node in regions:
                if (continued := self._keep_delivered(node)) is None:
                    identity = node.candidate.offer.occurrence.identity
                    self.violations.append(ConstraintViolation(identity, "cannot continue from the delivered pages"))
                    return
                kept.append(continued)
            regions = tuple(kept)
        self.seen_regions.update(node.candidate.offer.occurrence.identity for node in regions)
        if self.fixed_cuts.keys() - {node.candidate.offer.occurrence.identity for node in regions}:
            return
        if minimum.values and (overflow := tuple(minimum.over(self.context.capacities))):
            self.violations.extend(
                CapacityExceeded(self.root.identity, axis, used, capacity) for axis, used, capacity in overflow
            )
            return
        if retained:
            # Partitions cannot improve representation preferences or remove their
            # effects. Grant every other quality axis its best possible value; only
            # strict dominance is safe because ties still use the final partition key.
            self.context.work.consume(len(choices) + len(retained))
            optimistic = AllocationQuality(
                (),
                preference_tree(
                    candidate,
                    {offer.occurrence.identity: rank for offer, rank in choices},
                    self.policy,
                    self.context,
                ),
                frozenset(effect for offer, _ in choices for effect in offer.effects),
                (),
                0,
                (),
            )
            if any(compare_quality(previous, optimistic) == -1 for previous in retained):
                return
        initial: list[tuple[int, ...]] = []
        for node in regions:
            contract = node.candidate.offer.region
            assert contract is not None
            required = tuple(end for end in contract.required_ends if end < len(node.units))
            if contract.per:
                cuts = list(required)
                start = cuts[-1] if cuts else 0
                items = node.items
                while start < len(node.units) and items[-1] - items[start] >= contract.per:
                    # Break at the last legal end within the limit, or after a longer kept group.
                    limit = bisect_left(items, items[start] + contract.per)
                    index = bisect_right(node.legal_ends, limit) - 1
                    if index < 0 or node.legal_ends[index] <= start:
                        index += 1
                    start = node.legal_ends[index]
                    cuts.append(start)
                required = tuple(end for end in cuts if end < len(node.units))
            fixed = self.fixed_cuts.get(node.candidate.offer.occurrence.identity)
            ends = (*required, len(node.units)) if fixed is None else fixed
            if contract.weights is not None and len(contract.weights.prefix) != len(node.units) + 1:
                message = "page weights must cover every unit"
                raise LayoutInvariantError(message)
            if (contract.max_units is not None or contract.weights is not None) and (fixed is not None or required):
                self.context.work.consume(len(ends) + len(node.legal_ends))
                if (
                    not ends
                    or ends[-1] != len(node.units)
                    or ends != tuple(sorted(set(ends)))
                    or not set(ends) <= (set(node.legal_ends) or {0})
                ):
                    message = "region cuts must cover every unit at legal boundaries"
                    raise LayoutInvariantError(message)
            initial.append(ends)
        partition = tuple(initial)
        task = PartitionTask(
            next(self.assignment_ids), candidate, choices, regions, partition, probe=True, repair=repair
        )
        if repeated := self._repeated_text(task):
            task = replace(task, repeated_text=repeated)
        yield task
        # With no page weights to guide refinement, try splitting one region
        # at a time in case two pagers' controls cannot coexist.
        if len(regions) > 1 and not any(
            node.candidate.offer.region is not None and node.candidate.offer.region.weights is not None
            for node in regions
        ):
            for index, node in enumerate(regions):
                if node.candidate.offer.occurrence.identity not in self.fixed_cuts and len(node.legal_ends) <= 64:
                    unilateral = (*partition[:index], node.legal_ends or (0,), *partition[index + 1 :])
                    yield replace(task, cuts=unilateral, repair=False)

    def refine_probe(
        self, task: PartitionTask[RenderTargetT, PayloadT], violations: tuple[CandidateViolation, ...]
    ) -> Iterator[PartitionTask[RenderTargetT, PayloadT]]:
        # Try the heaviest page on the rejected axis first. Splitting
        # unrelated regions multiplies the number of views to certify.
        overflow = {v.axis for v in violations if isinstance(v, CapacityExceeded)}
        heaviest = 0
        split = None
        for index, (node, ends) in enumerate(zip(task.regions, task.cuts, strict=True)):
            offer = node.candidate.offer
            assert offer.region is not None
            weights = offer.region.weights
            if weights is None or weights.axis not in overflow or offer.occurrence.identity in self.fixed_cuts:
                continue
            self.context.work.consume(len(ends) + len(node.legal_ends))
            prefix = weights.prefix
            for start, end in zip((0, *ends[:-1]), ends, strict=True):
                size = prefix[end] - prefix[start]
                if size <= heaviest:
                    continue
                left = bisect_right(node.legal_ends, start)
                right = bisect_right(node.legal_ends, end) - 1
                if left < right:
                    goal = prefix[start] + size / 2
                    cut = min(node.legal_ends[left:right], key=lambda pos: abs(prefix[pos] - goal))
                    heaviest = size
                    split = index, cut
        if split is not None:
            index, cut = split
            ends = tuple(sorted((*task.cuts[index], cut)))
            yield replace(task, cuts=(*task.cuts[:index], ends, *task.cuts[index + 1 :]))
            yield replace(task, probe=False, expand_only=True)
            return
        refined: list[tuple[int, ...]] = []
        for node, ends in zip(task.regions, task.cuts, strict=True):
            self.context.work.consume(1 + len(node.legal_ends) + len(ends))
            available = [end for end in node.legal_ends if end not in ends]
            if node.candidate.offer.occurrence.identity in self.fixed_cuts or not available:
                refined.append(ends)
            else:
                start, end = max(zip((0, *ends[:-1]), ends, strict=True), key=lambda pair: pair[1] - pair[0])
                middle = min(available, key=lambda cut: (abs(cut - (start + end) / 2), cut))
                refined.append(tuple(sorted((*ends, middle))))
        if tuple(refined) != task.cuts:
            yield replace(task, cuts=tuple(refined), probe=True)
        # Certify the next probe before spending the allowance on its many
        # alternatives. Deferred expansion still explores every legal cut.
        yield replace(task, probe=False, expand_only=True)
