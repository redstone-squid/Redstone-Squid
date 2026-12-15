"""Portable spill and best-effort permissions preserve controls and expose content loss."""

from dataclasses import replace
from typing import Any

import pytest

import squid_ui as ui
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui import scene
from squid_ui.authoring.adaptations import Importance
from squid_ui.chrome import Chrome
from squid_ui.ext.discord.limits import ClassicLimits, EmbedLimits, V2Limits
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.planning import plan
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.planning.target import AdapterProfile, Target

DISCORD = AdapterProfile(DiscordAdapter, "spill.discord", "1")
SLACK = AdapterProfile(SlackAdapter, "spill.slack", "1")
SLACK_TARGETS: list[Target[Any, Any, Any, Any]] = [
    squid_ui.ext.slack.message_target(adapter=SLACK),
    squid_ui.ext.slack.home_target(adapter=SLACK),
]
SMALL_TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(DISCORD, limits=V2Limits(total_text=9)),
    classic_target(DISCORD, limits=ClassicLimits(embeds=EmbedLimits(field_value=4))),
    squid_ui.ext.html.target(),
    *(
        replace(target, limits=replace(target.limits, components=replace(target.limits.components, section_text=10)))
        for target in SLACK_TARGETS
    ),
]
CHROME = Chrome(and_n_more=lambda count: f"+{count}")


@pytest.mark.parametrize("target", SMALL_TARGETS, ids=lambda target: target.id)
def test_spill_keeps_the_higher_priority_field_and_counts_its_notice(target: Target[Any, Any, Any, Any]) -> None:
    node = ui.fields(
        ui.field("H", "high", key="high", importance=Importance.HIGH),
        ui.field("L", "low value too long", key="low", importance=Importance.LOW),
    ).spill()
    constrained = node.budget(prefer=9) if target.id == "html.semantic" else node
    result = plan(constrained, target=target, chrome=CHROME)
    wire = scene.Codec.dumps(result.scene)
    assert "high" in wire and "low value" not in wire and "+1" in wire
    assert [(event.message, event.path.split("/")[-1]) for event in result.report.events] == [("Omission", "low")]
    with pytest.raises(CompositionInfeasibleError):
        plan(constrained, target=target, chrome=CHROME, strict=True)


def test_best_effort_cannot_drop_controls_to_meet_a_component_limit() -> None:
    async def click(event: ui.PressEvent) -> None:
        pytest.fail("planning invoked a callback")

    node = ui.actions(ui.action("Keep", click, key="keep"), key="actions", overflow="menu").best_effort()
    with pytest.raises(CompositionInfeasibleError):
        plan(node, target=components_v2_target(DISCORD, limits=V2Limits(total_components=0)))
