"""Checked presentations retain source meaning through target composition."""

from collections.abc import Mapping
from typing import Literal

import pytest

import squid_ui as ui
from squid_ui.authoring.presentations import (
    alternative,
    alternatives,
    equivalent,
    present_text,
    ref,
)
from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord.planning.composition.v2 import V2CompositionRules
from squid_ui.ext.html.composition import HtmlCompositionRules
from squid_ui.ext.slack.composition import SlackCompositionRules
from squid_ui.ext.slack.scene import SlackMessage
from squid_ui.ext.slack.surfaces import MessageSurface
from squid_ui.planning.composition import (
    BuiltComposition,
    CandidateComposition,
    Evaluation,
    OccurrenceId,
    PlanningContext,
    SemanticOccurrence,
    TargetRules,
    WorkBudget,
    build_composition,
    select_composition,
)
from squid_ui.planning.realizations import Realization, TextRealization
from squid_ui.planning.semantic_index import semantic_graph
from squid_ui.target_types import Renderable, RenderTarget


def compose[BodyT, PreparationT, ResourceT](
    node: Renderable[RenderTarget, object],
    rules: TargetRules[RenderTarget, Realization, ResourceT, BodyT, PreparationT],
    *,
    selections: Mapping[OccurrenceId, str] | None = None,
    strict: bool = True,
    localization: Localization = NEUTRAL,
) -> tuple[
    CandidateComposition[RenderTarget, Realization],
    BuiltComposition[ResourceT, BodyT, PreparationT] | Evaluation[ResourceT, PreparationT],
]:
    context = PlanningContext(WorkBudget(1000), localization=localization, strict=strict)
    graph = semantic_graph(node)
    root = next(key for key, unit in graph.units.items() if unit.parent is None)
    occurrence = SemanticOccurrence(OccurrenceId(("root",)), graph, root)
    candidate = select_composition(occurrence, rules, context, selections=selections or {})
    assert isinstance(candidate, CandidateComposition)
    return candidate, build_composition(candidate, rules, context)


@pytest.mark.parametrize("target", ["v2", "slack", "html"])
def test_equivalent_combined_text_builds_on_each_target(target: Literal["v2", "slack", "html"]) -> None:
    source = ui.stack(ui.paragraph("3", key="width"), ui.paragraph("Java", key="edition"), key="source")
    group = alternatives(
        alternative(
            present_text(ref("width"), " / ", ref("edition"), key="summary"), key="compact", fidelity=equivalent()
        ),
        content=source,
        key="build",
    )
    match target:
        case "v2":
            candidate, result = compose(group, V2CompositionRules[RenderTarget]())
        case "slack":
            candidate, result = compose(group, SlackCompositionRules[RenderTarget, SlackMessage](MessageSurface()))
        case "html":
            candidate, result = compose(group, HtmlCompositionRules[RenderTarget]())
    assert isinstance(result, BuiltComposition)
    assert "".join(result.evaluation.text) == "3 / Java"
    text = candidate.children[0]
    assert text.offer.occurrence.sources == {ref("build", "source", "width"), ref("build", "source", "edition")}
    assert isinstance(text.offer.payload, TextRealization)
    assert text.offer.payload.provenance is not None


@pytest.mark.parametrize("change", ["merge", "remove", "relax"])
def test_alternative_cannot_cross_remove_or_relax_an_inner_budget(change: str) -> None:

    description = ui.paragraph("Description", key="description")
    title = ui.paragraph("Title", key="title")
    source = ui.stack(title, description.budget(prefer=100))
    match change:
        case "merge":
            presentation = present_text(ref("title"), ref("description"), key="combined").budget(prefer=100)
        case "remove":
            presentation = ui.stack(title, description)
        case _:
            presentation = ui.stack(title, description.budget(prefer=101))
    group = alternatives(alternative(presentation, key="changed", fidelity=equivalent()), content=source, key="group")
    with pytest.raises(LayoutInvariantError, match="Budgeted boundary"):
        compose(group, V2CompositionRules[RenderTarget]())
