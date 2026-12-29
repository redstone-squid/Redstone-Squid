"""Prove that every reachable view of a proposed allocation fits."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from itertools import pairwise
from math import prod

from squid_ui.errors import LayoutInvariantError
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
    OccurrenceId,
    PlanningContext,
    SharedResourceConflictError,
    TargetRules,
    WorkBudget,
    construct_composition,
    evaluate_composition,
)
from squid_ui.planning.fragments import FragmentTree
from squid_ui.planning.layout_snapshot import FamilyLayout
from squid_ui.planning.page_checks import allocation_checks
from squid_ui.planning.pagination.cursors import CursorCoordinator, MaterializedCursorRequest
from squid_ui.planning.region_costs import RegionCosts, RegionPageCost, SharedPageError
from squid_ui.planning.resources import EMPTY_COST, ResourceCost
from squid_ui.planning.reveals import PendingReveals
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
class _MeasuredPage[ResourceT, BodyT, PreparationT]:
    built: BuiltComposition[ResourceT, BodyT, PreparationT]
    costs: Mapping[OccurrenceId, ResourceCost]
    break_shortfalls: Mapping[tuple[OccurrenceId, int], int]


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
        self._region_costs: dict[
            int, tuple[CandidateComposition[RenderTargetT, PayloadT], RegionCosts[RenderTargetT, PayloadT] | None]
        ] = {}
        """Region costs by assignment root. Each entry keeps its root alive so the key stays unique."""

    def region_costs(
        self,
        root: CandidateComposition[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
    ) -> RegionCosts[RenderTargetT, PayloadT] | None:
        """Return this assignment's page costs, or None when its regions cannot be measured separately."""
        if id(root) not in self._region_costs:
            self._region_costs[id(root)] = root, RegionCosts.of(root, regions, self.rules, self.context)
        return self._region_costs[id(root)][1]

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
            certificate = self._certify_separate(family, regions)
            if certificate is not None:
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
            if self.context.certificate_scope is CertificateScope.ONWARD and any(
                page < len(regions[identity].settled) for identity, page in coordinates
            ):
                continue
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
                        dict(coordinates), complete=self.context.certificate_scope is not CertificateScope.VIEW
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
            and not allocation_checks(
                visible, admitted.evaluation, family, regions, self.policies, self.context
            ).violations
        )

    def _admit_page(
        self,
        visible: CandidateComposition[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
    ) -> AdmittedComposition[ResourceT, PreparationT] | FamilyRejection:
        """Check whole-message limits, recording the scoped costs that local checks need."""
        context = (
            replace(self.context, measure_scopes=True) if regions and not self.context.measure_scopes else self.context
        )
        try:
            admitted = evaluate_composition(visible, self.rules, context)
        except SharedResourceConflictError as error:
            # Conflict is contextual: separate pages may use different
            # values of one identity. Only coexistence is forbidden.
            admitted = Evaluation(
                violations=(
                    ConstraintViolation(
                        visible.offer.occurrence.identity, f"shared resource conflict: {error.identity}"
                    ),
                )
            )
        if isinstance(admitted, Evaluation):
            self.context.work.consume(len(admitted.violations))
            return FamilyRejection(admitted.violations)
        return admitted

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
        checks = allocation_checks(visible, admitted.evaluation, family, regions, self.policies, self.context)
        if checks.violations:
            self.context.work.consume(len(checks.violations))
            return FamilyRejection(checks.violations)
        return _MeasuredPage(
            construct_composition(admitted, self.rules, self.context), checks.costs, checks.break_shortfalls
        )

    def _certify_separate(
        self,
        family: PageFamily[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
    ) -> FamilyCertificate[OutputT] | FamilyRejection | None:
        """Check each region's pages once and bound every combination by summing the most expensive pages."""
        costs = self.region_costs(family.root, regions)
        if costs is None:
            return None
        peaks: dict[OccurrenceId, ResourceCost] = {}
        shortfalls: dict[tuple[OccurrenceId, int], int] = {}
        controls: set[str] = set()
        maximum = costs.fixed
        for identity, region in family.regions.items():
            pages: list[RegionPageCost] = []
            for index, (start, end) in enumerate(pairwise((0, *region.cuts))):
                self.context.work.consume()
                try:
                    page = costs.page(identity, start, end, index, len(region.cuts))
                except SharedPageError:
                    return None
                if isinstance(page, tuple):
                    return FamilyRejection(page)
                pages.append(page)
                shortfalls[identity, end] = page.shortfall
            visible = frozenset[str]().union(*(page.controls for page in pages))
            if not controls.isdisjoint(visible):
                # Two regions claim one control. Building their views reports the conflict.
                return None
            controls.update(visible)
            maximum += _peak(page.cost for page in pages)
            peaks[identity] = _peak(page.body for page in pages)

        # Each axis's maximum is attained by choosing its most expensive page in each region.
        violations = tuple(
            CapacityExceeded(family.root.offer.occurrence.identity, axis, used, capacity)
            for axis, used, capacity in maximum.over(self.context.capacities)
        )
        if violations:
            return FamilyRejection(violations)

        rules, finalize = self.rules, self.finalize
        context = self.context
        work_limit = context.work.limit

        def assemble_view(coordinates: Mapping[OccurrenceId, int]) -> OutputT:
            # The search's allowance may be spent by the time a reader turns a page.
            view = replace(context, work=WorkBudget(work_limit))
            ((_, visible),) = family.combinations(view, coordinates)
            visible = family.contextualize(visible, FamilyLayout(family, view).for_view(coordinates), view)
            admitted = evaluate_composition(visible, rules, view)
            if isinstance(admitted, Evaluation):
                message = "the target rejected a page combination that its region costs admit"
                raise LayoutInvariantError(message)
            return finalize(construct_composition(admitted, rules, view), view)

        self.certified_combinations += prod(len(region.cuts) for region in family.regions.values())
        return FamilyCertificate(peaks, shortfalls, (), assemble_view)


def _peak(costs: Iterable[ResourceCost]) -> ResourceCost:
    """The most any one page spends on each axis."""
    peak: dict[Axis, int] = {}
    for cost in costs:
        for axis, used in cost.values.items():
            peak[axis] = max(peak.get(axis, 0), used)
    return ResourceCost(peak)
