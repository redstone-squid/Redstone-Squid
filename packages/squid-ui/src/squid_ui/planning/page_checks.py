"""Check one visible page combination against region contracts, budgets and message limits."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from squid_ui.authoring.adaptations import Budgeted
from squid_ui.planning.allocation import PageFamily
from squid_ui.planning.allocation_policy import RegionPolicy
from squid_ui.planning.composition import (
    CandidateComposition,
    CandidateViolation,
    CapacityExceeded,
    ConstraintViolation,
    Evaluation,
    OccurrenceId,
    Placement,
    PlanningContext,
    SharedResourceConflictError,
    TargetRules,
    UnsupportedCapability,
    evaluate_composition,
)
from squid_ui.planning.fragments import FragmentTree
from squid_ui.planning.resources import EMPTY_COST, ResourceCost
from squid_ui.planning.semantic_correspondence import budget_floor
from squid_ui.target_types import Axis


@dataclass(frozen=True, slots=True)
class AllocationChecks:
    violations: tuple[CandidateViolation, ...]
    costs: Mapping[OccurrenceId, ResourceCost]
    """What each region's page uses, leaving out the characters of its page controls."""
    break_shortfalls: Mapping[tuple[OccurrenceId, int], int]
    reserved: ResourceCost
    """Room that budgets and goals hold back beyond what the view uses."""


def allocation_checks[RenderTargetT, PayloadT, ResourceT, PreparationT](
    visible: CandidateComposition[RenderTargetT, PayloadT],
    evaluation: Evaluation[ResourceT, PreparationT],
    family: PageFamily[RenderTargetT, PayloadT],
    regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
    policies: Mapping[OccurrenceId, RegionPolicy],
    context: PlanningContext,
) -> AllocationChecks:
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
                and node.items[coverage.end - 1] - node.items[coverage.start] >= contract.per
                # Units kept together stay on one page even past the limit.
                and any(coverage.start < end < coverage.end for end in node.legal_ends)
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
    return AllocationChecks(tuple(violations), costs, break_shortfalls, extra)


@dataclass(frozen=True, slots=True)
class MeasuredView:
    evaluation: Evaluation[Any, Any]
    checks: AllocationChecks


def measure_view[RenderTargetT, PayloadT](
    visible: CandidateComposition[RenderTargetT, PayloadT],
    family: PageFamily[RenderTargetT, PayloadT],
    regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
    rules: TargetRules[RenderTargetT, PayloadT, Any, Any, Any],
    context: PlanningContext,
) -> MeasuredView | tuple[CandidateViolation, ...]:
    """Measure a view even if it exceeds the message's capacities. Return any other violations."""
    root = visible.offer.occurrence.identity

    def local(violations: tuple[CandidateViolation, ...]) -> tuple[CandidateViolation, ...]:
        return tuple(v for v in violations if not (isinstance(v, CapacityExceeded) and v.occurrence == root))

    try:
        admitted = evaluate_composition(visible, rules, replace(context, measure_scopes=True))
    except SharedResourceConflictError as error:
        return (ConstraintViolation(root, f"shared resource conflict: {error.identity}"),)
    evaluation = admitted if isinstance(admitted, Evaluation) else admitted.evaluation
    if violations := local(evaluation.violations):
        return violations
    checks = allocation_checks(visible, evaluation, family, regions, {}, context)
    if violations := local(checks.violations):
        return violations
    return MeasuredView(evaluation, checks)
