from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import override

import squid_ui as ui
from squid_ui.authoring.semantic import Paragraph
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.composition.v2 import V2CompositionRules
from squid_ui.planning.allocation_policy import SearchCompletion, SearchDiagnostics
from squid_ui.planning.composition import (
    BuiltComposition,
    CandidateComposition,
    CapacityExceeded,
    DiscoveryCompletion,
    Evaluation,
    OccurrenceId,
    OfferDiscovery,
    PlanningContext,
    SemanticOccurrence,
    WorkBudget,
)
from squid_ui.planning.errors import (
    CompositionSearchExhaustedError,
)
from squid_ui.planning.realizations import Realization
from squid_ui.planning.search.coordinator import search_composition
from squid_ui.planning.semantic_index import semantic_graph
from squid_ui.target_types import Axis, RenderTarget


def occurrence(node: ui.Renderable[RenderTarget, object]) -> SemanticOccurrence[RenderTarget]:
    graph = semantic_graph(node)
    root = next(reference for reference, unit in graph.units.items() if unit.parent is None)
    return SemanticOccurrence(OccurrenceId(("root",)), graph, root)


def finish[R, B, P, C](built: BuiltComposition[R, B, P], context: PlanningContext) -> BuiltComposition[R, B, P]:
    context.work.consume()
    return built


@dataclass(frozen=True, slots=True)
class FaultRules(V2CompositionRules[RenderTarget]):
    stage: str = ""
    fail_at: int = 2
    calls: dict[str, int] = field(default_factory=dict)

    def checkpoint(self, stage: str, context: PlanningContext) -> None:
        self.calls[stage] = self.calls.get(stage, 0) + 1
        if self.stage == stage and self.calls[stage] == self.fail_at:
            context.work.consume(context.work.remaining + 1)

    @override
    def offers(
        self, occurrence: SemanticOccurrence[RenderTarget], context: PlanningContext
    ) -> OfferDiscovery[RenderTarget, Realization]:
        if isinstance(occurrence.graph.units[occurrence.reference].value, Paragraph):
            self.checkpoint("offers", context)
        return super().offers(occurrence, context)

    @override
    def evaluate(
        self, candidate: CandidateComposition[RenderTarget, Realization], context: PlanningContext
    ) -> Evaluation[object, discord_scene.ComponentsV2]:
        self.checkpoint("evaluate", context)
        return super().evaluate(candidate, context)

    @override
    def build(self, preparation: discord_scene.ComponentsV2, context: PlanningContext) -> discord_scene.ComponentsV2:
        self.checkpoint("build", context)
        if self.stage == "mismatch" and self.calls["build"] == self.fail_at:
            return replace(preparation, children=())
        return super().build(preparation, context)

    @override
    def validate(
        self,
        body: discord_scene.ComponentsV2,
        expected: Evaluation[object, discord_scene.ComponentsV2],
        context: PlanningContext,
    ) -> None:
        self.checkpoint("validate", context)
        super().validate(body, expected, context)

    def finalize(
        self,
        built: BuiltComposition[object, discord_scene.ComponentsV2, discord_scene.ComponentsV2],
        context: PlanningContext,
    ) -> BuiltComposition[object, discord_scene.ComponentsV2, discord_scene.ComponentsV2]:
        self.checkpoint("finalize", context)
        return finish(built, context)


def alternatives() -> ui.Renderable[RenderTarget, object]:
    source = ui.paragraph("original", key="text")
    return ui.presentations.alternatives(
        ui.presentations.alternative(source, key="a", fidelity=ui.presentations.equivalent()),
        ui.presentations.alternative(
            ui.paragraph("another", key="text"), key="b", fidelity=ui.presentations.equivalent()
        ),
        content=source,
        key="choice",
    )


def test_tight_budget_certifies_the_preferred_alternative_first() -> None:
    result = search_composition(
        occurrence(alternatives()), FaultRules(), PlanningContext(WorkBudget(75)), finalize=finish
    )
    assert result.diagnostics.completion == SearchCompletion.EXHAUSTED
    assert result.diagnostics.certified_combinations == 1
    assert result.allocation.select().evaluation.text == ("original",)


def test_exhaustion_reports_the_rejected_candidate_limit() -> None:
    violation = CapacityExceeded(OccurrenceId(("root",)), Axis.DISPLAY_TEXT, 5024, 4000)
    error = CompositionSearchExhaustedError(
        SearchDiagnostics(
            SearchCompletion.EXHAUSTED, optimal=False, work_used=49999, work_limit=50000, violations=(violation,)
        )
    )
    assert "candidate exceeded display_text, used 5024 of 4000" in str(error)
    assert error.context["candidate_overflow"] == {"limit": "display_text", "used": 5024, "capacity": 4000}


@dataclass(frozen=True, slots=True)
class DiscoveryRules:
    discover: Callable[[SemanticOccurrence[RenderTarget], PlanningContext], OfferDiscovery[RenderTarget, Realization]]
    target: V2CompositionRules[RenderTarget] = V2CompositionRules()

    def offers(
        self, occurrence: SemanticOccurrence[RenderTarget], context: PlanningContext
    ) -> OfferDiscovery[RenderTarget, Realization]:
        return self.discover(occurrence, context)

    def evaluate(
        self, candidate: CandidateComposition[RenderTarget, Realization], context: PlanningContext
    ) -> Evaluation[object, discord_scene.ComponentsV2]:
        return self.target.evaluate(candidate, context)

    def build(self, preparation: discord_scene.ComponentsV2, context: PlanningContext) -> discord_scene.ComponentsV2:
        return self.target.build(preparation, context)

    def validate(
        self,
        body: discord_scene.ComponentsV2,
        expected: Evaluation[object, discord_scene.ComponentsV2],
        context: PlanningContext,
    ) -> None:
        self.target.validate(body, expected, context)


def test_partial_discovery_can_return_output_without_claiming_optimality() -> None:
    target = V2CompositionRules[RenderTarget]()

    def partial_offers(
        occurrence: SemanticOccurrence[RenderTarget], context: PlanningContext
    ) -> OfferDiscovery[RenderTarget, Realization]:
        return replace(target.offers(occurrence, context), completion=DiscoveryCompletion.EXHAUSTED)

    rules = DiscoveryRules(partial_offers)
    result = search_composition(
        occurrence(ui.paragraph("Body")), rules, PlanningContext(WorkBudget(1000)), finalize=finish
    )
    assert result.allocation.select().evaluation.text == ("Body",)
    assert result.diagnostics.completion == SearchCompletion.EXHAUSTED
