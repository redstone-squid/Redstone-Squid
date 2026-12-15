"""Closed content neither publishes controls nor advances its remembered pagers."""

from typing import Any
from unittest.mock import Mock

import pytest

import squid_ui as ui
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui import scene
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.html import scene as html_scene
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.interactions import ActionResponder, Actor, PressEvent
from squid_ui.planning import plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.target import AdapterProfile, Target
from squid_ui.presentation_state import PresentationState
from tests.support.planning import retained_allocation

DISCORD = AdapterProfile(DiscordAdapter, "disclosures.discord", "1")
SLACK = AdapterProfile(SlackAdapter, "disclosures.slack", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(DISCORD),
    classic_target(DISCORD),
    squid_ui.ext.html.target(),
    squid_ui.ext.slack.message_target(adapter=SLACK),
    squid_ui.ext.slack.home_target(adapter=SLACK),
]


async def untouched(event: ui.PressEvent) -> None:
    pytest.fail("planning called hidden content")


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
async def test_disclosure_only_binds_visible_controls_and_rebuilds_on_open(target: Target[Any, Any, Any, Any]) -> None:
    session = PresentationState()
    node = ui.details(
        "More",
        ui.actions(ui.action("Hidden action", untouched, key="hidden"), key="actions", overflow="menu"),
        key="details",
    )
    closed = plan(node, target=target, session=session)
    assert closed.certificate is CertificateScope.FAMILY
    assert set(closed.bindings) == {"details.toggle"}
    assert "Hidden action" not in scene.Codec.dumps(closed.scene)
    assert not session.node_values
    session.apply_updates(closed.session_updates)
    responder = Mock(spec=ActionResponder)
    await closed.bindings["details.toggle"].handler(PressEvent(Actor("reader"), responder, context=None))
    responder.acknowledge.assert_awaited_once()
    responder.invalidate.assert_called_once()
    opened = plan(node, target=target, session=session)
    assert retained_allocation(opened) is not retained_allocation(closed)
    assert set(opened.bindings) == {"details.toggle", "hidden"}
    if isinstance(opened.scene.body, html_scene.HtmlBody):
        details = opened.scene.body.children[0]
        assert isinstance(details, html_scene.HtmlElement) and details.tag == html_scene.HtmlTag.DETAILS
        assert details.action == html_scene.HtmlActionRef("details.toggle")
        assert html_scene.HtmlAttribute(html_scene.HtmlAttributeName.OPEN, value=True) in details.attributes
