"""Score certified page families and retain those not dominated in allocation quality."""

from collections.abc import Collection, Mapping
from dataclasses import replace
from types import MappingProxyType

from squid_ui.authoring.presentations import FidelityEffect
from squid_ui.paths import sort_key
from squid_ui.planning.allocation import AllocationSnapshot, PageFamily
from squid_ui.planning.allocation_policy import AllocationQuality, PreferenceTree, RegionPolicy, compare_quality
from squid_ui.planning.certification import FamilyCertificate
from squid_ui.planning.composition import CandidateComposition, OccurrenceId, PlanningContext, RealizationOffer
from squid_ui.planning.resources import EMPTY_COST


class AllocationFrontier[RenderTargetT, PayloadT, OutputT]:
    """Keep complete certified snapshots for the nondominated search results.

    One frontier belongs to one search. A certificate covers every reachable
    output, either individually or by proving independent sibling costs.
    """

    def __init__(self, context: PlanningContext, policies: Mapping[OccurrenceId, RegionPolicy]) -> None:
        self.context = context
        self.policies = policies
        self._retained: list[tuple[AllocationQuality, AllocationSnapshot[OutputT]]] = []

    @property
    def has_result(self) -> bool:
        return bool(self._retained)

    def qualities(self) -> tuple[AllocationQuality, ...]:
        """Return incumbent qualities for optimistic assignment pruning."""
        return tuple(quality for quality, _ in self._retained)

    def consider(
        self,
        family: PageFamily[RenderTargetT, PayloadT],
        choices: tuple[tuple[RealizationOffer[RenderTargetT, PayloadT], int], ...],
        regions: Collection[OccurrenceId],
        certificate: FamilyCertificate[OutputT],
    ) -> bool:
        """Score and retain a feasible family; return whether it meets all soft goals and breaks."""
        self.context.work.consume(1 + len(choices) + len(regions) + len(self.policies) + len(self._retained))
        quality, satisfied = score_family(family, choices, regions, certificate, self.policies, self.context)
        if not any(
            compare_quality(previous, quality) == -1
            or (compare_quality(previous, quality) == 0 and previous.tie_order <= quality.tie_order)
            for previous, _ in self._retained
        ):
            self.context.work.consume(len(self._retained) + len(certificate.pages) + len(regions) + len(choices))
            survivors = [
                (previous, allocation)
                for previous, allocation in self._retained
                if compare_quality(quality, previous) not in (-1, 0)
            ]
            family = replace(
                family,
                regions=MappingProxyType(
                    {
                        identity: replace(region, allocation=certificate.peaks.get(identity, EMPTY_COST))
                        for identity, region in family.regions.items()
                    }
                ),
            )
            self.context.work.consume(sum(1 + len(page.coordinates) for page in certificate.pages))
            allocation = AllocationSnapshot.certify(
                family,
                certificate.pages,
                tuple(
                    sorted(
                        ((offer.occurrence.identity, offer.key) for offer, _ in choices),
                        key=lambda item: sort_key(item[0].path),
                    )
                ),
                assemble_view=certificate.assemble_view,
            )
            self._retained = [*survivors, (quality, allocation)]
        return satisfied

    def best(self) -> tuple[AllocationSnapshot[OutputT], tuple[AllocationQuality, ...]]:
        """Return the selected snapshot and all nondominated qualities in tie order.

        Call after `has_result` confirms that the search retained a family.
        """
        _, allocation = min(self._retained, key=lambda entry: entry[0].tie_order)
        qualities = tuple(entry[0] for entry in sorted(self._retained, key=lambda entry: entry[0].tie_order))
        return allocation, qualities


def preference_tree[RenderTargetT, PayloadT](
    candidate: CandidateComposition[RenderTargetT, PayloadT],
    ranks: Mapping[OccurrenceId, int],
    policies: Mapping[OccurrenceId, RegionPolicy],
    context: PlanningContext,
) -> PreferenceTree:
    own: list[int] = []
    children: list[tuple[int, PreferenceTree]] = []

    def visit(part: CandidateComposition[RenderTargetT, PayloadT]) -> None:
        context.work.consume()
        own.append(ranks[part.offer.occurrence.identity])
        for child in part.children:
            if child.offer.region is not None or child.offer.preference_priority is not None:
                priority = policies.get(
                    child.offer.occurrence.identity, RegionPolicy(priority=child.offer.preference_priority or 0)
                ).priority
                children.append((priority, preference_tree(child, ranks, policies, context)))
            else:
                visit(child)

    visit(candidate)
    return PreferenceTree(tuple(sorted(own, reverse=True)), tuple(children))


def score_family[RenderTargetT, PayloadT, OutputT](
    family: PageFamily[RenderTargetT, PayloadT],
    choices: tuple[tuple[RealizationOffer[RenderTargetT, PayloadT], int], ...],
    regions: Collection[OccurrenceId],
    certificate: FamilyCertificate[OutputT],
    policies: Mapping[OccurrenceId, RegionPolicy],
    context: PlanningContext,
) -> tuple[AllocationQuality, bool]:
    """Return the family's quality and whether every soft goal and break is met."""
    ranks = {offer.occurrence.identity: rank for offer, rank in choices}
    preferences = preference_tree(family.root, ranks, policies, context)
    minimums: list[int] = []
    axes = sorted({goal.axis for policy in policies.values() for goal in policy.goals if not goal.hard})
    for axis in axes:
        context.work.consume(1 + sum(len(value.goals) for value in policies.values()))
        deficits = [
            max(0, goal.minimum - certificate.peaks.get(identity, EMPTY_COST).get(axis)) if identity in regions else 0
            for identity, region_policy in policies.items()
            for goal in region_policy.goals
            if goal.axis == axis and not goal.hard
        ]
        minimums.extend(sorted(deficits, reverse=True))
    effects: frozenset[FidelityEffect] = frozenset(effect for offer, _ in choices for effect in offer.effects)
    tie = tuple(
        sorted(
            (
                sort_key(offer.occurrence.identity.path),
                offer.key,
                family.regions[offer.occurrence.identity].tie_break
                if offer.occurrence.identity in family.regions
                else (),
            )
            for offer, _ in choices
        )
    )
    break_shortfalls = tuple(sorted(certificate.break_shortfalls.values(), reverse=True))
    quality = AllocationQuality(
        tuple(minimums),
        preferences,
        effects,
        break_shortfalls,
        sum(len(region.cuts) - 1 for region in family.regions.values()),
        tie,
        context.changed_forms(offer for offer, _ in choices),
    )
    satisfied = not any(minimums) and not any(break_shortfalls)
    return quality, satisfied
