"""Authored budgets use target resource counts without granting content loss."""

from collections.abc import Mapping
from typing import Literal

import pytest

import squid_ui as ui
from squid_ui.content.assets import Asset
from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.composition.v2 import V2CompositionRules
from squid_ui.ext.html import scene as html_scene
from squid_ui.ext.html.composition import HtmlCompositionRules
from squid_ui.ext.slack import scene as slack_scene
from squid_ui.ext.slack.composition import SlackCompositionRules
from squid_ui.ext.slack.scene import SlackMessage
from squid_ui.ext.slack.surfaces import MessageSurface
from squid_ui.paths import Wrapped
from squid_ui.planning.composition import (
    BuiltComposition,
    CandidateComposition,
    CapacityExceeded,
    Evaluation,
    OccurrenceId,
    PlanningContext,
    SemanticOccurrence,
    TargetRules,
    UnsupportedCapability,
    WorkBudget,
    build_composition,
    select_composition,
)
from squid_ui.planning.realizations import Realization
from squid_ui.planning.resources import ResourceCost
from squid_ui.planning.semantic_index import semantic_graph
from squid_ui.target_types import Axis, Renderable, RenderTarget


def evaluate[BodyT, PreparationT, ResourceT](
    node: Renderable[RenderTarget, object],
    rules: TargetRules[RenderTarget, Realization, ResourceT, BodyT, PreparationT],
    *,
    localization: Localization = NEUTRAL,
    strict: bool = True,
    selections: Mapping[OccurrenceId, str] | None = None,
) -> Evaluation[ResourceT, PreparationT]:
    context = PlanningContext(WorkBudget(1000), localization=localization, strict=strict)
    graph = semantic_graph(node)
    occurrence = SemanticOccurrence(OccurrenceId(("root",)), graph, next(iter(graph.units)))
    candidate = select_composition(occurrence, rules, context, selections=selections or {})
    assert isinstance(candidate, CandidateComposition)
    result = build_composition(candidate, rules, context)
    return result.evaluation if isinstance(result, BuiltComposition) else result


def on_target(
    node: Renderable[RenderTarget, object], target: Literal["v2", "html", "slack"], *, strict: bool = True
) -> (
    Evaluation[object, discord_scene.ComponentsV2]
    | Evaluation[Asset, html_scene.HtmlBody]
    | Evaluation[Asset, slack_scene.SlackMessage]
):
    match target:
        case "v2":
            return evaluate(node, V2CompositionRules[RenderTarget](), strict=strict)
        case "html":
            return evaluate(node, HtmlCompositionRules[RenderTarget](), strict=strict)
        case "slack":
            return evaluate(node, SlackCompositionRules[RenderTarget, SlackMessage](MessageSurface()), strict=strict)


@pytest.mark.parametrize("strict", [True, False])
def test_text_limit_rejects_without_authorizing_truncation(strict: bool) -> None:
    result = on_target(ui.paragraph("four").budget(prefer=3), "v2", strict=strict)
    assert result.violations == (CapacityExceeded(OccurrenceId(("root",)), Axis.DISPLAY_TEXT, 4, 3),)
    assert result.effects == ()
    assert result.text == ("four",)


def test_nested_budgets_check_each_scope_and_each_axis() -> None:
    node = ui.stack(
        ui.paragraph("abc", key="inner").budget(prefer=2),
        ui.paragraph("tail", key="tail"),
        key="layout",
    ).budget(prefer=6, limits={Axis.COMPONENTS: 1})
    result = on_target(node, "v2")
    assert result.scoped_costs[OccurrenceId(("root",))] == ResourceCost({Axis.DISPLAY_TEXT: 7, Axis.COMPONENTS: 2})
    assert set(result.violations) == {
        CapacityExceeded(OccurrenceId(("root",)), Axis.DISPLAY_TEXT, 7, 6),
        CapacityExceeded(OccurrenceId(("root",)), Axis.COMPONENTS, 2, 1),
        CapacityExceeded(OccurrenceId(("root", "layout", Wrapped("inner"))), Axis.DISPLAY_TEXT, 3, 2),
    }


def test_shared_attachments_count_once_per_scope_even_after_a_sibling_uses_them() -> None:
    asset = ui.file(b"data", filename="report.txt")
    node = ui.stack(
        ui.download(asset, key="outside"),
        ui.stack(ui.download(asset, key="first"), ui.download(asset, key="second"), key="inside").budget(
            limits={Axis.ATTACHMENTS: 0}
        ),
        key="layout",
    ).budget(limits={Axis.ATTACHMENTS: 1, Axis.COMPONENTS: 6})
    result = on_target(node, "v2")
    assert result.cost.get(Axis.ATTACHMENTS) == 1
    assert result.cost.get(Axis.COMPONENTS) == 6
    assert result.violations == (
        CapacityExceeded(OccurrenceId(("root", "layout", Wrapped("inside"))), Axis.ATTACHMENTS, 1, 0),
    )


@pytest.mark.parametrize("target", ["html", "slack"])
def test_unsupported_axis_is_rejected_even_with_zero_usage(target: Literal["html", "slack"]) -> None:
    result = on_target(ui.paragraph("Body").budget(limits={Axis.COMPONENTS: 0}), target)
    assert result.cost.get(Axis.COMPONENTS) == 0
    assert result.violations == (UnsupportedCapability(OccurrenceId(("root",)), "resource budget: components"),)
