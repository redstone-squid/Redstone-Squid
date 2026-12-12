"""Shared accounting and construction contracts for explicitly selected candidates."""

from dataclasses import dataclass, replace

import pytest

import squid_ui as sl
from squid_ui.authoring.presentations import ref
from squid_ui.content.assets import Asset
from squid_ui.errors import DrawInvariantError, LayoutInvariantError, LayoutSearchExhaustedError
from squid_ui.planning.composition import (
    BuiltComposition,
    CandidateComposition,
    CapacityExceeded,
    Evaluation,
    OccurrenceId,
    OfferDiscovery,
    PlanningContext,
    RealizationOffer,
    ResourceIdentity,
    SemanticOccurrence,
    SharedResources,
    SharedUse,
    WorkBudget,
    build_composition,
)
from squid_ui.planning.resources import ResourceCost
from squid_ui.planning.semantic_index import semantic_graph
from squid_ui.target_types import Axis, RenderTarget


def test_conflicting_resource_values_or_costs_are_invalid() -> None:
    asset = sl.file(b"x", filename="x.schem")
    use = SharedUse(ResourceIdentity("attachment", asset.key), asset, ResourceCost({Axis.ATTACHMENTS: 1}))
    for conflicting in (replace(use, value=replace(asset, name="other.schem")), replace(use, cost=ResourceCost())):
        with pytest.raises(LayoutInvariantError, match="conflicting declarations"):
            SharedResources.combine((use, conflicting))


@dataclass(frozen=True, slots=True)
class TextRules:
    limit: int = 20
    construction_suffix: str = ""

    def offers(
        self, occurrence: SemanticOccurrence[RenderTarget], context: PlanningContext
    ) -> OfferDiscovery[RenderTarget, str]:
        context.work.consume()
        return OfferDiscovery((RealizationOffer(occurrence, "literal", "hello"),))

    def evaluate(
        self, candidate: CandidateComposition[RenderTarget, str], context: PlanningContext
    ) -> Evaluation[Asset, str]:
        context.work.consume()
        length = len(candidate.offer.payload)
        violations = (
            (CapacityExceeded(candidate.offer.occurrence.identity, Axis.DISPLAY_TEXT, length, self.limit),)
            if length > self.limit
            else ()
        )
        return Evaluation(
            ResourceCost({Axis.DISPLAY_TEXT: length}),
            violations=violations,
            effects=candidate.offer.effects,
            preparation=candidate.offer.payload,
        )

    def build(self, preparation: str, context: PlanningContext) -> str:
        context.work.consume()
        return preparation + self.construction_suffix

    def validate(self, body: str, expected: Evaluation[Asset, str], context: PlanningContext) -> None:
        context.work.consume()
        if len(body) != expected.cost.get(Axis.DISPLAY_TEXT):
            message = "built text disagrees with evaluated cost"
            raise DrawInvariantError(message)


def test_one_budget_spans_offers_evaluation_construction_and_validation() -> None:
    rules, context = TextRules(), PlanningContext(WorkBudget(7))
    occurrence = SemanticOccurrence(
        OccurrenceId(("root",)), semantic_graph(sl.paragraph("hello", key="text")), ref("text")
    )
    (offer,) = rules.offers(occurrence, context).offers
    result = build_composition(CandidateComposition(offer), rules, context)
    assert isinstance(result, BuiltComposition)
    assert result.body == "hello"
    assert context.work.spent == 7
    with pytest.raises(LayoutSearchExhaustedError):
        rules.offers(occurrence, context)


def test_construction_mismatch_is_not_repaired_by_another_fitting_pass() -> None:
    rules, context = TextRules(construction_suffix="extra"), PlanningContext(WorkBudget(100))
    occurrence = SemanticOccurrence(
        OccurrenceId(("root",)), semantic_graph(sl.paragraph("hello", key="text")), ref("text")
    )
    (offer,) = rules.offers(occurrence, context).offers
    with pytest.raises(DrawInvariantError, match="disagrees"):
        build_composition(CandidateComposition(offer), rules, context)
    assert context.work.spent == 7
