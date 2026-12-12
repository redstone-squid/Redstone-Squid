"""Explicit prose shortening preserves styling and never changes control behavior."""

from dataclasses import replace
from typing import Any, Literal

import pytest

import squid_ui as sl
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui import scene
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import ClassicLimits, V2Limits
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.html import scene as html_scene
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.planning import OccurrenceId, plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.planning.target import AdapterProfile, Target
from tests.support.planning import retained_allocation

DISCORD = AdapterProfile(DiscordAdapter, "truncate.discord", "1")
SLACK = AdapterProfile(SlackAdapter, "truncate.slack", "1")
SLACK_TARGETS: list[Target[Any, Any, Any, Any]] = [
    squid_ui.ext.slack.message_target(adapter=SLACK),
    squid_ui.ext.slack.home_target(adapter=SLACK),
]
TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(DISCORD, limits=V2Limits(total_text=10)),
    classic_target(DISCORD, limits=ClassicLimits(content=10)),
    squid_ui.ext.html.target(),
    *(
        replace(target, limits=replace(target.limits, components=replace(target.limits.components, section_text=10)))
        for target in SLACK_TARGETS
    ),
]


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
@pytest.mark.parametrize("keep", ["head", "tail"])
def test_truncation_retains_the_requested_end_and_reports_loss(
    target: Target[Any, Any, Any, Any], keep: Literal["head", "tail"]
) -> None:
    node = sl.paragraph("abcdefghijklmnopqrst", key="body").truncate(keep=keep)
    constrained = node.budget(prefer=10) if target.id == "html.semantic" else node
    result = plan(constrained, target=target)
    assert result.certificate is CertificateScope.FAMILY
    expected = "abcdefghi…" if keep == "head" else "…lmnopqrst"
    rendered = (
        squid_ui.ext.html.Renderer().draw(result.scene, plan=result)
        if isinstance(result.scene.body, html_scene.HtmlBody)
        else scene.Codec.dumps(result.scene)
    )
    assert expected in rendered
    assert any(event.code == "composition.effect" and event.message == "Shortening" for event in result.report.events)
    with pytest.raises(CompositionInfeasibleError):
        plan(constrained, target=target, strict=True)


def test_truncation_cannot_discard_or_shorten_a_control() -> None:
    async def click(event: sl.PressEvent) -> None:
        pytest.fail("planning invoked a callback")

    target = replace(
        TARGETS[0], limits=replace(TARGETS[0].limits, components=replace(TARGETS[0].limits.components, button_label=2))
    )
    node = sl.actions(sl.action("Long label", click, key="action"), key="actions", overflow="menu").truncate()
    with pytest.raises(CompositionInfeasibleError):
        plan(node, target=target)


def test_lossless_pagination_precedes_shortening() -> None:
    target = components_v2_target(DISCORD, limits=V2Limits(total_text=30))
    node = sl.paginated(sl.paragraph("x" * 40, key="body").truncate(), key="r", title="R")
    result = plan(node, target=target)
    assert result.certificate is CertificateScope.FAMILY
    region = OccurrenceId(("root", "r"))
    text: list[str] = []
    for page_index in range(len(retained_allocation(result).regions[region].cuts)):
        page = retained_allocation(result).select({region: page_index})
        text.extend(
            node.content
            for node in page.scene.body.children
            if isinstance(node, discord_scene.Text) and set(node.content) == {"x"}
        )
        assert not any(event.code == "composition.effect" for event in page.report.events)
    assert "".join(text) == "x" * 40
