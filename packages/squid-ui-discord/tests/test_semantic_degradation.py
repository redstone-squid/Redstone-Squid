"""Semantic content is lossless unless the author explicitly grants loss."""

import pytest

from squid_ui.authoring.adaptations import Importance
from squid_ui.authoring.semantic import Paragraph, Stack
from squid_ui.ext.discord import DISCORD_V2_DPY27
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.planning import plan
from squid_ui.planning.composition_search import CompositionInfeasibleError


def test_semantic_prose_is_lossless_by_default() -> None:
    with pytest.raises(CompositionInfeasibleError):
        plan(Paragraph("x" * 5000), target=DISCORD_V2_DPY27)


def test_truncate_explicitly_grants_prose_loss() -> None:
    result = plan(Paragraph("x" * 5000).truncate(), target=DISCORD_V2_DPY27)

    assert len(result.scene.expect_body(discord_scene.ComponentsV2).children[0].content) == 4000  # type: ignore[union-attr]
    assert result.report.events[0].severity.value == "degradation"


def test_the_nearest_shortening_permission_wins() -> None:
    body = "HEAD " + "x" * 5000 + " TAIL"
    result = plan(Stack((Paragraph(body).truncate(keep="tail"),)).truncate(), target=DISCORD_V2_DPY27)

    content = result.scene.expect_body(discord_scene.ComponentsV2).children[0].content  # type: ignore[union-attr]
    assert content.endswith("TAIL") and "HEAD" not in content


def test_intact_withdraws_an_inherited_permission() -> None:
    with pytest.raises(CompositionInfeasibleError):
        plan(Stack((Paragraph("x" * 5000).intact(),)).best_effort(), target=DISCORD_V2_DPY27)


def test_a_permission_inside_intact_applies_again() -> None:
    result = plan(Stack((Paragraph("x" * 5000).truncate(),)).intact(), target=DISCORD_V2_DPY27)

    assert len(result.scene.expect_body(discord_scene.ComponentsV2).children[0].content) == 4000  # type: ignore[union-attr]


def test_optional_explicitly_grants_whole_node_loss() -> None:
    result = plan((Paragraph("x" * 4000), Paragraph("footnote").optional()), target=DISCORD_V2_DPY27)

    assert len(result.scene.expect_body(discord_scene.ComponentsV2).children) == 1
    assert any(event.code == "composition.effect" and event.message == "Omission" for event in result.report.events)


def test_optional_importance_orders_whole_region_loss() -> None:
    result = plan(
        (
            Paragraph("x" * 3980),
            Paragraph("low priority").optional(importance=Importance.LOW),
            Paragraph("high priority").optional(importance=Importance.HIGH),
        ),
        target=DISCORD_V2_DPY27,
    )

    contents = [child.content for child in result.scene.expect_body(discord_scene.ComponentsV2).children]  # type: ignore[union-attr]
    assert contents == ["x" * 3980, "high priority"]


def test_best_effort_only_relaxes_prose() -> None:
    result = plan(Paragraph("x" * 5000).best_effort(), target=DISCORD_V2_DPY27)

    assert len(result.scene.expect_body(discord_scene.ComponentsV2).children[0].content) == 4000  # type: ignore[union-attr]
