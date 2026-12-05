"""Explicit prose shortening preserves styling and never changes control behavior."""

from dataclasses import replace
from typing import Any, Literal

import pytest

import squid_ui as sl
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui import scene
from squid_ui.authoring.adaptations import Importance
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import ClassicLimits, V2Limits
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.primitives import nodes as native
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.html import scene as html_scene
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.planning import OccurrenceId, plan
from squid_ui.planning.adapter import AdapterProfile
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.composition_search import CompositionInfeasibleError, CompositionUnsupportedError
from squid_ui.planning.target import Target
from squid_ui.target_types import RenderTarget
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


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_styled_shortening_keeps_balanced_markup(target: Target[Any, Any, Any, Any]) -> None:
    node = sl.paragraph(sl.strong("abcdefghijklmnopqrst")).truncate()
    constrained = node.budget(prefer=10) if target.id == "html.semantic" else node
    result = plan(constrained, target=target)
    wire = scene.Codec.dumps(result.scene)
    assert "abc" in wire and "abcdefghijklmnopqrst" not in wire
    if isinstance(result.scene.body, html_scene.HtmlBody):
        assert "<strong>abcdefghi</strong>…" in squid_ui.ext.html.Renderer().draw(result.scene, plan=result)
    else:
        assert "**abcde**…" in wire if target.id.startswith("discord") else "*abcdefg*…" in wire


def test_full_text_is_lossless_even_with_truncation_permission() -> None:
    result = plan(sl.paragraph("Fits").truncate(), target=TARGETS[0], strict=True)
    assert "Fits" in scene.Codec.dumps(result.scene)
    assert not any(event.code == "composition.effect" for event in result.report.events)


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


@pytest.mark.parametrize("reverse", [False, True])
def test_importance_preserves_the_higher_priority_prose(reverse: bool) -> None:
    nodes = [sl.paragraph("AAAAAA", importance=Importance.HIGH), sl.paragraph("BBBBBB", importance=Importance.LOW)]
    result = plan(
        sl.stack(*(reversed(nodes) if reverse else nodes)).truncate(),
        target=components_v2_target(DISCORD, limits=V2Limits(total_text=8)),
    )
    wire = scene.Codec.dumps(result.scene)
    assert "AAAAAA" in wire and "BBBBBB" not in wire


def test_truncated_native_text_pages_before_it_shortens_in_regions() -> None:
    target = components_v2_target(DISCORD, limits=V2Limits(total_text=30))
    result = plan(sl.paginated(native.Text("x" * 40).truncate(), key="r", title="R"), target=target)
    assert result.certificate is CertificateScope.FAMILY
    region = OccurrenceId(("root", "r"))
    text = [
        node.content
        for page_index in range(len(retained_allocation(result).regions[region].cuts))
        for node in retained_allocation(result).select({region: page_index}).scene.body.children
        if isinstance(node, discord_scene.Text) and set(node.content) == {"x"}
    ]
    assert "".join(text) == "x" * 40


def test_heading_importance_precedes_body_and_note() -> None:
    result = plan(
        sl.stack(sl.note("BBBBBB"), sl.paragraph("CCCCCC"), sl.heading("AAAAAA")).truncate(),
        target=components_v2_target(DISCORD, limits=V2Limits(total_text=12)),
    )
    wire = scene.Codec.dumps(result.scene)
    assert "AAAAAA" in wire and "BBBBBB" not in wire


def test_unsupported_block_shortening_reports_its_capability() -> None:
    with pytest.raises(CompositionUnsupportedError) as error:
        plan(sl.paragraph(sl.md("```py\nprint(123456789)\n```")).truncate(), target=TARGETS[0])
    assert "shortening inline fence" in str(error.value.diagnostics.violations)


@pytest.mark.parametrize("node", [sl.paragraph("Remove"), sl.heading("Remove"), sl.note("Remove"), sl.code("Remove")])
def test_zero_text_grant_can_remove_all_prose_with_an_explicit_effect(
    node: sl.adaptations.Adaptable[RenderTarget],
) -> None:
    result = plan(node.truncate(), target=components_v2_target(DISCORD, limits=V2Limits(total_text=0)))
    assert not result.scene.body.children
    assert any(event.message == "Shortening" for event in result.report.events)


@pytest.mark.parametrize("keep, expected", [("head", "A…"), ("tail", "…B")])
def test_shortening_never_changes_a_mention_identifier(keep: Literal["head", "tail"], expected: str) -> None:
    content = sl.mention(123456789)
    result = plan(sl.paragraph(t"A{content}B").truncate(keep=keep), target=TARGETS[0])
    assert result.scene.body.children == (discord_scene.Text(expected, sl.text.Markup.DISCORD_MARKDOWN),)
    assert [event.message for event in result.report.events] == ["Shortening"]


@pytest.mark.parametrize(
    "target",
    [
        components_v2_target(DISCORD, limits=V2Limits(total_text=22)),
        classic_target(DISCORD, limits=ClassicLimits(content=22)),
        squid_ui.ext.html.target(),
        *(
            replace(
                target, limits=replace(target.limits, components=replace(target.limits.components, section_text=22))
            )
            for target in SLACK_TARGETS
        ),
    ],
    ids=lambda target: target.id,
)
def test_shortened_links_retain_destinations_on_every_target(target: Target[Any, Any, Any, Any]) -> None:
    label = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    content = sl.paragraph(sl.text_link(label, "https://x.co")).truncate()
    if target.id == "html.semantic":
        content = content.budget(prefer=6)
    result = plan(content, target=target)
    wire = scene.Codec.dumps(result.scene)
    assert "https://x.co" in wire
    assert label not in wire
    assert [event.message for event in result.report.events] == ["Shortening"]
