"""Fit independent presentation choices in an additive text flow."""

from collections.abc import Callable
from dataclasses import dataclass, field

from squid_ui.authoring.presentations import FidelityEffect
from squid_ui.paths import Path, sort_key
from squid_ui.planning.allocation_policy import dense_ranks
from squid_ui.planning.composition import (
    DiscoveryCompletion,
    OfferDiscovery,
    PlanningContext,
    RealizationOffer,
    SemanticOccurrence,
    TextFlowRules,
)
from squid_ui.target_types import Axis

type Choices[R, P] = tuple[tuple[RealizationOffer[R, P], int], ...]
type State = tuple[int, int, frozenset[FidelityEffect]]
type Score = tuple[tuple[tuple[int, int], ...], int, tuple[int, ...]]


@dataclass(slots=True)
class _Variant[R, P]:
    choices: list[tuple[RealizationOffer[R, P], int]] = field(default_factory=list)
    characters: int = 0
    components: int = 0


@dataclass(frozen=True, slots=True)
class FlowSolutions[R, P]:
    assignments: tuple[Choices[R, P], ...]
    widths: tuple[int, ...]
    generated: int


class TextFlow[R, P]:
    """Collect fixed content and disjoint choice scopes, then merge scopes in path order."""

    def __init__(
        self,
        rules: TextFlowRules[R, P],
        discover: Callable[[SemanticOccurrence[R]], OfferDiscovery[R, P]],
        context: PlanningContext,
    ) -> None:
        self.rules = rules
        self.discover = discover
        self.context = context
        self.fixed = _Variant[R, P]()
        self.groups: list[tuple[Path, int, list[_Variant[R, P]]]] = []

    def _collect(self, occurrence: SemanticOccurrence[R], variant: _Variant[R, P]) -> bool:
        self.context.work.consume()
        discovery = self.discover(occurrence)
        if discovery.completion is not DiscoveryCompletion.COMPLETE or not discovery.offers:
            return False
        domain = discovery.offers
        priority = domain[0].preference_priority
        # Each independent choice owns one preference scope. Nested choices or
        # priorities would require the full preference tree at a merge boundary.
        separate = priority is not None
        if (separate and variant is not self.fixed) or (len(domain) > 1 and not separate):
            return False
        variants: list[_Variant[R, P]] = []
        ranks = dense_ranks(tuple(offer.preference for offer in domain))
        for offer, rank in zip(domain, ranks, strict=True):
            self.context.work.consume()
            if offer.preference_priority != priority:
                return False
            if self.context.forbids(offer.effects):
                if separate:
                    continue
                return False
            if (
                offer.region is not None
                or offer.fragments is not None
                or offer.atomic is not None
                or offer.interaction
                or offer.binding is not None
                or offer.form is not None
                or offer.rejections
                or (offer.effects and not separate)
            ):
                return False
            cost = self.rules.text_flow_cost(offer, self.context)
            if cost is None:
                return False
            part = _Variant[R, P]() if separate else variant
            part.characters += cost[0]
            part.components += cost[1]
            part.choices.append((offer, rank))
            if not all(self._collect(child, part) for child in offer.children):
                return False
            if separate:
                variants.append(part)
        if priority is not None:
            variants.sort(key=lambda part: part.choices[0][0].key)
            self.groups.append((occurrence.identity.path, priority, variants))
        return True

    def solve(self, root: SemanticOccurrence[R]) -> FlowSolutions[R, P] | None:
        if Axis.DISPLAY_TEXT not in self.context.capacities or Axis.COMPONENTS not in self.context.capacities:
            return None
        if not self._collect(root, self.fixed) or len(self.groups) < 2:
            return None
        self.groups.sort(key=lambda group: sort_key(group[0]))
        max_chars = self.context.capacities[Axis.DISPLAY_TEXT]
        max_components = self.context.capacities[Axis.COMPONENTS]
        # At equal cost and identical source-scoped losses, every suffix is feasible
        # for both prefixes. Adding its ranks preserves worst-first preference order.
        # Variant indices in path order give the same tie as the full selection:
        # the first different offer key precedes all of that offer's descendants.
        # Changes from the delivered forms add up, so they can precede that tie.
        states: dict[State, Score] = {(self.fixed.characters, self.fixed.components, frozenset()): ((), 0, ())}
        widths: list[int] = []
        generated = 0
        for _, priority, variants in self.groups:
            changes = [self.context.changed_forms(offer for offer, _ in variant.choices) for variant in variants]
            following: dict[State, Score] = {}
            for (chars, components, effects), (ranks, changed, indices) in states.items():
                for index, variant in enumerate(variants):
                    self.context.work.consume(1 + len(indices) + len(effects))
                    generated += 1
                    size, count = chars + variant.characters, components + variant.components
                    if size > max_chars or count > max_components:
                        continue
                    offer, rank = variant.choices[0]
                    key = (size, count, effects.union(offer.effects))
                    score = (
                        tuple(sorted((*ranks, (priority, rank)), reverse=True)) if rank else ranks,
                        changed + changes[index],
                        (*indices, index),
                    )
                    if (previous := following.get(key)) is None or score < previous:
                        following[key] = score
            states = following
            widths.append(len(states))

        # With every cost now known to fit, preferences precede fidelity. Keep
        # one deterministic witness per loss set for the ordinary allocation frontier.
        best_ranks = min((score[0] for score in states.values()), default=())
        witnesses: dict[frozenset[FidelityEffect], tuple[int, tuple[int, ...]]] = {}
        for (_, _, losses), (ranks, changed, indices) in states.items():
            self.context.work.consume(1 + len(indices))
            if ranks == best_ranks and ((witness := witnesses.get(losses)) is None or (changed, indices) < witness):
                witnesses[losses] = changed, indices

        assignments = []
        for _, indices in sorted(witnesses.values()):
            selected = list(self.fixed.choices)
            for (_, _, variants), index in zip(self.groups, indices, strict=True):
                choices = variants[index].choices
                self.context.work.consume(len(choices))
                selected.extend(choices)
            assignments.append(tuple(selected))
        return FlowSolutions(tuple(assignments), tuple(widths), generated)
