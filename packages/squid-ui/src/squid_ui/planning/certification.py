"""Prove that every reachable view of a proposed allocation fits."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from math import prod
from typing import Any

from squid_ui.authoring.adaptations import Budgeted
from squid_ui.interactions import ActionBinding
from squid_ui.layout import FactUnavailableError
from squid_ui.planning.allocation import CertifiedPage, PageFamily
from squid_ui.planning.allocation_policy import RegionPolicy
from squid_ui.planning.composition import (
    AdmittedComposition,
    BuiltComposition,
    CandidateComposition,
    CandidateViolation,
    CapacityExceeded,
    CertificateScope,
    ConstraintViolation,
    Evaluation,
    IndependentPageRules,
    OccurrenceId,
    Placement,
    PlanningContext,
    SharedResourceConflictError,
    TargetRules,
    UnsupportedCapability,
    WorkBudget,
    construct_composition,
    evaluate_composition,
)
from squid_ui.planning.fragments import FragmentTree
from squid_ui.planning.layout_snapshot import FamilyLayout
from squid_ui.planning.pagination.cursors import CursorCoordinator, MaterializedCursorRequest
from squid_ui.planning.realizations import ActionsRealization, ControlRealization, SelectRealization, TextRealization
from squid_ui.planning.resources import EMPTY_COST, ResourceCost
from squid_ui.planning.reveals import PendingReveals
from squid_ui.planning.semantic_correspondence import budget_floor
from squid_ui.target_types import Axis


@dataclass(frozen=True, slots=True)
class FamilyCertificate[OutputT]:
    """Measurements and certified output for a feasible page family."""

    peaks: Mapping[OccurrenceId, ResourceCost]
    break_shortfalls: Mapping[tuple[OccurrenceId, int], int]
    pages: tuple[CertifiedPage[OutputT], ...]
    assemble_view: Callable[[Mapping[OccurrenceId, int]], OutputT] | None = None


@dataclass(frozen=True, slots=True)
class FamilyRejection:
    """The first visible page that failed certification."""

    violations: tuple[CandidateViolation, ...]


@dataclass(frozen=True, slots=True)
class MeasuredView:
    """What one view uses, whether or not it fits the message."""

    visible: CandidateComposition[Any, Any]
    cost: ResourceCost
    """Usage of the whole message, including space held back by budgets."""

    region_costs: Mapping[OccurrenceId, ResourceCost]
    """What each region's page uses, leaving out the characters of its page controls."""

    shared: bool
    """Whether a region uses a resource that another part of the message could share."""


def _only_oversized(visible: CandidateComposition[Any, Any], violations: tuple[CandidateViolation, ...]) -> bool:
    root = visible.offer.occurrence.identity
    return all(isinstance(violation, CapacityExceeded) and violation.occurrence == root for violation in violations)


@dataclass(frozen=True, slots=True)
class _MeasuredPage[ResourceT, BodyT, PreparationT]:
    built: BuiltComposition[ResourceT, BodyT, PreparationT]
    costs: Mapping[OccurrenceId, ResourceCost]
    break_shortfalls: Mapping[tuple[OccurrenceId, int], int]


@dataclass(frozen=True, slots=True)
class _AllocationChecks:
    violations: tuple[CandidateViolation, ...]
    costs: dict[OccurrenceId, ResourceCost]
    break_shortfalls: dict[tuple[OccurrenceId, int], int]
    reserved: ResourceCost
    """Space that budgets and goals hold back beyond what the view uses."""


def _allocation_checks[RenderTargetT, PayloadT, ResourceT, PreparationT](
    visible: CandidateComposition[RenderTargetT, PayloadT],
    evaluation: Evaluation[ResourceT, PreparationT],
    family: PageFamily[RenderTargetT, PayloadT],
    regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
    policies: Mapping[OccurrenceId, RegionPolicy],
    context: PlanningContext,
) -> _AllocationChecks:
    violations: list[CandidateViolation] = []
    costs: dict[OccurrenceId, ResourceCost] = {}
    break_shortfalls: dict[tuple[OccurrenceId, int], int] = {}
    navigation_chars: dict[OccurrenceId, int] = {}

    def visit(part: CandidateComposition[RenderTargetT, PayloadT]) -> ResourceCost:
        context.work.consume()
        extra = EMPTY_COST
        for child in part.children:
            extra += visit(child)
        occurrence = part.offer.occurrence
        coverage = occurrence.fragment
        identity = coverage.logical if coverage is not None else occurrence.identity
        cost = evaluation.scoped_costs.get(occurrence.identity, EMPTY_COST)
        navigation_chars[occurrence.identity] = (
            cost.get(Axis.DISPLAY_TEXT)
            if occurrence.placement == Placement.NAVIGATION
            else sum(navigation_chars[child.offer.occurrence.identity] for child in part.children)
        )
        if identity in regions and coverage is not None and occurrence.placement != Placement.NAVIGATION:
            node = regions[identity]
            contract = node.candidate.offer.region
            assert contract is not None
            # A character grant covers content and authored chrome. Navigation has
            # its own exact cost in the enclosing composition.
            navigation = sum(
                evaluation.scoped_costs.get(child.offer.occurrence.identity, EMPTY_COST).get(Axis.DISPLAY_TEXT)
                for child in part.children
                if child.offer.occurrence.placement == Placement.NAVIGATION
            )
            body_cost = ResourceCost(
                {**cost.values, Axis.DISPLAY_TEXT: max(0, cost.get(Axis.DISPLAY_TEXT) - navigation)}
            )
            costs[identity] = body_cost
            if contract.chars is not None:
                if Axis.DISPLAY_TEXT not in evaluation.resource_axes:
                    violations.append(UnsupportedCapability(identity, "character page limit"))
                elif body_cost.get(Axis.DISPLAY_TEXT) > contract.chars:
                    violations.append(
                        CapacityExceeded(identity, Axis.DISPLAY_TEXT, body_cost.get(Axis.DISPLAY_TEXT), contract.chars)
                    )
            if (
                contract.per is not None
                and coverage.end > coverage.start
                and coverage.start // contract.per != (coverage.end - 1) // contract.per
            ):
                violations.append(ConstraintViolation(identity, "authored item page boundary"))
            if any(coverage.start < boundary < coverage.end for boundary in contract.required_ends):
                violations.append(ConstraintViolation(identity, "authored item page boundary"))
            ends = family.regions[identity].cuts
            if coverage.end == ends[-1]:
                break_shortfalls[(identity, coverage.end)] = int(
                    bool(node.units) and coverage.end - coverage.start < contract.widows
                )
            else:
                break_shortfalls[(identity, coverage.end)] = int(body_cost.get(Axis.DISPLAY_TEXT) < contract.min_fill)
            for goal in policies.get(identity, RegionPolicy()).goals:
                context.work.consume()
                if goal.axis not in evaluation.resource_axes:
                    violations.append(UnsupportedCapability(identity, f"allocation goal: {goal.axis.value}"))
                elif goal.hard:
                    extra += ResourceCost(
                        {goal.axis: max(0, goal.minimum - body_cost.get(goal.axis) - extra.get(goal.axis))}
                    )
            costs[identity] = body_cost + extra
        semantic = occurrence.graph.units[occurrence.reference].value
        budget = semantic if isinstance(semantic, Budgeted) else None
        if budget is not None and (characters := budget.characters) is not None:
            actual = cost.get(Axis.DISPLAY_TEXT) - navigation_chars[occurrence.identity]
            extra += ResourceCost(
                {
                    Axis.DISPLAY_TEXT: max(
                        0,
                        budget_floor(occurrence.graph, occurrence.reference, occurrence.ancestors())
                        - actual
                        - extra.get(Axis.DISPLAY_TEXT),
                    )
                }
            )
            ceiling = characters.ceiling
            if actual + extra.get(Axis.DISPLAY_TEXT) > ceiling:
                violations.append(
                    CapacityExceeded(
                        occurrence.identity,
                        Axis.DISPLAY_TEXT,
                        actual + extra.get(Axis.DISPLAY_TEXT),
                        ceiling,
                    )
                )
        if budget is not None:
            violations.extend(
                CapacityExceeded(occurrence.identity, axis, used, cap)
                for axis, used, cap in (cost + extra).over(budget.limits)
            )
        return extra

    extra = visit(visible)
    violations.extend(
        CapacityExceeded(visible.offer.occurrence.identity, axis, used, cap)
        for axis, used, cap in (evaluation.cost + extra).over(context.capacities)
    )
    return _AllocationChecks(tuple(violations), costs, break_shortfalls, extra)


def _portable_navigation[R, P](page: CandidateComposition[R, P]) -> bool:
    """Whether every navigation offer on ``page`` is a portable paragraph, button group, or select.

    Those realize to independent top-level components, so certifying them with one part
    keeps holding once the parts are joined. Target-native navigation may not.
    """
    pending = [page]
    while pending:
        candidate = pending.pop()
        offer = candidate.offer
        if offer.occurrence.placement is Placement.NAVIGATION and type(offer.payload) not in _PORTABLE_NAVIGATION:
            return False
        pending.extend(candidate.children)
    return True


_PORTABLE_NAVIGATION = (TextRealization, ActionsRealization, ControlRealization, SelectRealization)


class FamilyCertifier[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT, OutputT]:
    """Certify families within one search, retaining progress if its allowance expires."""

    def __init__(
        self,
        rules: TargetRules[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT],
        context: PlanningContext,
        policies: Mapping[OccurrenceId, RegionPolicy],
        finalize: Callable[[BuiltComposition[ResourceT, BodyT, PreparationT], PlanningContext], OutputT],
    ) -> None:
        self.rules = rules
        self.context = context
        self.policies = policies
        self.finalize = finalize
        self.certified_combinations = 0
        self._independent_parts: dict[int, tuple[CandidateComposition[RenderTargetT, PayloadT], ...] | None] = {}
        """Top-level parts by the ID of the root they came from."""
        self._independent_pages: dict[
            tuple[int, int, int, int, int], _MeasuredPage[ResourceT, BodyT, PreparationT] | FamilyRejection | None
        ] = {}
        """Pages by region, bounds, page number and page count, whatever cuts the other regions have."""
        self._identified: list[object] = []
        """Keeps the objects behind the IDs above alive, so none is reused."""

    def certify(
        self,
        family: PageFamily[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
    ) -> FamilyCertificate[OutputT] | FamilyRejection:
        """Return a fit certificate or violations that rule out this allocation."""
        if (
            self.context.certificate_scope is CertificateScope.FAMILY
            and not self.context.inspect_layout
            and sum(len(region.pages) > 1 for region in family.regions.values()) >= 2
            and not any(policy.goals for policy in self.policies.values())
        ):
            rules = self.rules
            if (
                isinstance(rules, IndependentPageRules)
                and (parts := self._parts(family.root, rules)) is not None
                and (certificate := self._certify_independent(family, regions, parts, rules.join_independent_pages))
                is not None
            ):
                return certificate
        peaks: dict[OccurrenceId, ResourceCost] = {}
        page_violations: dict[tuple[OccurrenceId, int], int] = {}
        pages: list[CertifiedPage[OutputT]] = []
        selected: dict[OccurrenceId, int] | None = None
        if self.context.certificate_scope is CertificateScope.VIEW:
            selected = self.shown_pages(family)
        layout = FamilyLayout(family, self.context, selected) if family.regions or self.context.inspect_layout else None
        snapshot = layout.snapshot if layout is not None and self.context.inspect_layout else None
        for coordinates, visible in family.combinations(self.context, selected):
            self.context.work.consume()
            if family.regions:
                assert layout is not None
                try:
                    visible = family.contextualize(visible, layout.for_view(dict(coordinates)), self.context)
                except FactUnavailableError as error:
                    return FamilyRejection((ConstraintViolation(visible.offer.occurrence.identity, str(error)),))
            measured = self._measure_page(visible, family, regions)
            if isinstance(measured, FamilyRejection):
                return measured
            for identity, cost in measured.costs.items():
                self.context.work.consume()
                previous = peaks.get(identity, EMPTY_COST)
                peaks[identity] = ResourceCost(
                    {axis: max(cost.get(axis), previous.get(axis)) for axis in {*cost.values, *previous.values}}
                )
            # Count each logical page once, even across many sibling combinations.
            for key, shortfall in measured.break_shortfalls.items():
                self.context.work.consume()
                page_violations[key] = max(page_violations.get(key, 0), shortfall)
            built = measured.built
            if snapshot is not None:
                built = replace(
                    built,
                    layout=snapshot.context(
                        dict(coordinates), complete=self.context.certificate_scope is CertificateScope.FAMILY
                    ),
                    choices=snapshot.choices,
                )
            self.context.work.consume()
            pages.append(CertifiedPage(coordinates, self.finalize(built, self.context)))
            self.certified_combinations += 1
        return FamilyCertificate(peaks, page_violations, tuple(pages))

    def shown_pages(self, family: PageFamily[RenderTargetT, PayloadT]) -> dict[OccurrenceId, int]:
        """Return the page of each region that the reader will see, chosen as presentation will choose it."""
        reveals = PendingReveals.resolve(
            family.root.offer.occurrence.graph, self.context.presentation, family.regions, self.context.work.consume
        ).pages
        coordinator = CursorCoordinator(self.context.presentation, self.context.positions)
        return {
            identity: coordinator.grant(
                MaterializedCursorRequest(region.cursor_key, len(region.pages), owner=region.owner),
                page=self.context.page_overrides.get(identity),
                reveal=reveals.get(identity),
            ).page
            for identity, region in family.regions.items()
        }

    def page_fits(
        self,
        family: PageFamily[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
        selected: Mapping[OccurrenceId, int],
    ) -> bool:
        """Measure the view at the selected pages without building or certifying it."""
        layout = FamilyLayout(family, self.context)
        ((_, visible),) = family.combinations(self.context, selected)
        visible = family.contextualize(visible, layout.for_view(selected), self.context)
        admitted = self._admit_page(visible, regions)
        return (
            not isinstance(admitted, FamilyRejection)
            and not _allocation_checks(
                visible, admitted.evaluation, family, regions, self.policies, self.context
            ).violations
        )

    def measure_view(
        self,
        family: PageFamily[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
        selected: Mapping[OccurrenceId, int],
    ) -> MeasuredView | None:
        """Measure the view at the selected pages, even one too large for the message.

        Return None when it breaks any limit besides the capacity of the whole message.
        """
        layout = FamilyLayout(family, self.context)
        ((_, visible),) = family.combinations(self.context, selected)
        visible = family.contextualize(visible, layout.for_view(selected), self.context)
        admitted = self._evaluate_page(visible, regions)
        evaluation = admitted.evaluation if isinstance(admitted, AdmittedComposition) else admitted
        if not _only_oversized(visible, evaluation.violations):
            return None
        checks = _allocation_checks(visible, evaluation, family, regions, self.policies, self.context)
        if not _only_oversized(visible, checks.violations):
            return None
        return MeasuredView(
            visible,
            evaluation.cost + checks.reserved,
            checks.costs,
            any(
                resources and any(path[: len(identity.path)] == identity.path for identity in regions)
                for path, resources in ((scope.path, used) for scope, used in evaluation.scoped_resources.items())
            ),
        )

    def _admit_page(
        self,
        visible: CandidateComposition[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
    ) -> AdmittedComposition[ResourceT, PreparationT] | FamilyRejection:
        """Check whole-message limits, recording the scoped costs that local checks need."""
        admitted = self._evaluate_page(visible, regions)
        if isinstance(admitted, Evaluation):
            self.context.work.consume(len(admitted.violations))
            return FamilyRejection(admitted.violations)
        return admitted

    def _evaluate_page(
        self,
        visible: CandidateComposition[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
    ) -> AdmittedComposition[ResourceT, PreparationT] | Evaluation[ResourceT, PreparationT]:
        context = (
            replace(self.context, measure_scopes=True) if regions and not self.context.measure_scopes else self.context
        )
        try:
            return evaluate_composition(visible, self.rules, context)
        except SharedResourceConflictError as error:
            # Conflict is contextual: separate pages may use different
            # values of one identity. Only coexistence is forbidden.
            return Evaluation(
                violations=(
                    ConstraintViolation(
                        visible.offer.occurrence.identity, f"shared resource conflict: {error.identity}"
                    ),
                )
            )

    def _measure_page(
        self,
        visible: CandidateComposition[RenderTargetT, PayloadT],
        family: PageFamily[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
    ) -> _MeasuredPage[ResourceT, BodyT, PreparationT] | FamilyRejection:
        admitted = self._admit_page(visible, regions)
        if isinstance(admitted, FamilyRejection):
            return admitted
        # Admission already checked whole-message limits. Regions and measured budgets
        # additionally need their local allocations checked before construction.
        if not regions and not admitted.has_budgets:
            return _MeasuredPage(construct_composition(admitted, self.rules, self.context), {}, {})
        checks = _allocation_checks(visible, admitted.evaluation, family, regions, self.policies, self.context)
        if checks.violations:
            self.context.work.consume(len(checks.violations))
            return FamilyRejection(checks.violations)
        return _MeasuredPage(
            construct_composition(admitted, self.rules, self.context), checks.costs, checks.break_shortfalls
        )

    def _parts(
        self,
        root: CandidateComposition[RenderTargetT, PayloadT],
        rules: IndependentPageRules[RenderTargetT, PayloadT, BodyT],
    ) -> tuple[CandidateComposition[RenderTargetT, PayloadT], ...] | None:
        """Split a root once, since every partition of one assignment shares it."""
        if id(root) not in self._independent_parts:
            self._independent_parts[id(root)] = rules.independent_page_parts(root, self.context)
            self._identified.append(root)
        return self._independent_parts[id(root)]

    def _independent_page(
        self,
        family: PageFamily[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
        part: CandidateComposition[RenderTargetT, PayloadT],
        index: int,
    ) -> _MeasuredPage[ResourceT, BodyT, PreparationT] | FamilyRejection | None:
        """Measure one page of a top-level part, or return None if the parts cannot be checked separately."""
        identity = part.offer.occurrence.identity
        region = family.regions.get(identity)
        if region is None:
            source, key = part, (id(part), 0, 0, 0, 1)
        elif region.contract.chrome.counts_only:
            source = regions[identity]
            start = region.cuts[index - 1] if index else 0
            key = (id(source), start, region.cuts[index], index, len(region.cuts))
        else:
            return self._measure_independent(family, regions, part, index)
        if key not in self._independent_pages:
            self._independent_pages[key] = self._measure_independent(family, regions, part, index)
            self._identified.append(source)
        return self._independent_pages[key]

    def _measure_independent(
        self,
        family: PageFamily[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
        part: CandidateComposition[RenderTargetT, PayloadT],
        index: int,
    ) -> _MeasuredPage[ResourceT, BodyT, PreparationT] | FamilyRejection | None:
        identity = part.offer.occurrence.identity
        page = part
        if (region := family.regions.get(identity)) is not None:
            layout = FamilyLayout(PageFamily(family.root, {identity: region}), self.context)
            try:
                page = family.contextualize(region.pages[index], layout.for_view({identity: index}), self.context)
            except FactUnavailableError:
                return None
        return self._measure_page(page, family, regions) if _portable_navigation(page) else None

    def _certify_independent(
        self,
        family: PageFamily[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
        independent_parts: tuple[CandidateComposition[RenderTargetT, PayloadT], ...],
        join: Callable[[tuple[BodyT, ...]], BodyT],
    ) -> FamilyCertificate[OutputT] | FamilyRejection | None:
        """Check each top-level part once and bound every combination by summing peaks."""
        peaks: dict[OccurrenceId, ResourceCost] = {}
        shortfalls: dict[tuple[OccurrenceId, int], int] = {}
        parts: list[tuple[OccurrenceId | None, tuple[BuiltComposition[ResourceT, BodyT, PreparationT], ...]]] = []
        seen_bindings: set[str] = set()
        maximum = EMPTY_COST
        for child in independent_parts:
            identity = child.offer.occurrence.identity
            region = family.regions.get(identity)
            variants: list[BuiltComposition[ResourceT, BodyT, PreparationT]] = []
            axes: dict[Axis, int] = {}
            region_axes: dict[Axis, int] = {}
            keys: set[str] = set()
            for index in range(len(region.pages) if region is not None else 1):
                self.context.work.consume()
                measured = self._independent_page(family, regions, child, index)
                if measured is None or isinstance(measured, FamilyRejection):
                    return measured
                built = measured.built
                if built.evaluation.resources.uses or built.forms or seen_bindings.intersection(built.bindings):
                    return None
                keys.update(built.bindings)
                variants.append(built)
                for axis, used in built.evaluation.cost.values.items():
                    axes[axis] = max(axes.get(axis, 0), used)
                for axis, used in measured.costs.get(identity, EMPTY_COST).values.items():
                    region_axes[axis] = max(region_axes.get(axis, 0), used)
                shortfalls.update(measured.break_shortfalls)
            seen_bindings.update(keys)
            maximum += ResourceCost(axes)
            if region is not None:
                peaks[identity] = ResourceCost(region_axes)
            parts.append((identity if region is not None else None, tuple(variants)))

        # Each axis's maximum is attained by choosing its most expensive page in each region.
        violations = tuple(
            CapacityExceeded(family.root.offer.occurrence.identity, axis, used, capacity)
            for axis, used, capacity in maximum.over(self.context.capacities)
        )
        if violations:
            return FamilyRejection(violations)

        context, finalize = self.context, self.finalize
        work_limit = context.work.limit

        def assemble_view(coordinates: Mapping[OccurrenceId, int]) -> OutputT:
            selected = tuple(
                variants[coordinates[identity] if identity is not None else 0] for identity, variants in parts
            )
            cost = EMPTY_COST
            bindings: dict[str, ActionBinding] = {}
            owners: dict[str, str] = {}
            for part in selected:
                cost += part.evaluation.cost
                bindings.update(part.bindings)
                owners.update(part.interaction_owners)
            built = BuiltComposition[ResourceT, BodyT, PreparationT](
                join(tuple(part.body for part in selected)),
                Evaluation(
                    additive_cost=cost,
                    text=tuple(text for part in selected for text in part.evaluation.text),
                ),
                bindings,
                interaction_owners=owners,
            )
            return finalize(built, replace(context, work=WorkBudget(work_limit)))

        self.certified_combinations += prod(len(variants) for _, variants in parts)
        return FamilyCertificate(peaks, shortfalls, (), assemble_view)
