"""Entity discovery preserves ownership, defaults and each target's native limits."""

from typing import Any
from unittest.mock import Mock

import pytest

import squid_ui as ui
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui.content.entity import EntityKind, EntityRef, EntityType
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.html import scene as html_scene
from squid_ui.ext.slack import scene as slack_scene
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.interactions import ActionResponder, Actor, EntitySelectionEvent, SelectionEvent
from squid_ui.planning import (
    plan,
)
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.target import AdapterProfile, Target
from squid_ui.presentation_state import PresentationState

DISCORD = AdapterProfile(DiscordAdapter, "entities.discord", "1")
SLACK = AdapterProfile(SlackAdapter, "entities.slack", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(DISCORD),
    classic_target(DISCORD),
    squid_ui.ext.html.target(),
    squid_ui.ext.slack.message_target(adapter=SLACK),
    squid_ui.ext.slack.home_target(adapter=SLACK),
]
ADA = EntityRef(EntityKind.USER, 1)
GRACE = EntityRef(EntityKind.USER, 2)


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
async def test_native_entity_picker_keeps_controlled_defaults_and_dispatch(target: Target[Any, Any, Any, Any]) -> None:
    changes: list[ui.EntityEvent] = []

    async def changed(event: ui.EntityEvent) -> None:
        changes.append(event)

    session = PresentationState()
    node = ui.paginated(
        ui.entity_picker(key="people", entity_type=EntityType.USER, selection=(ADA,), on_change=changed),
        key="r",
        title="R",
    )
    result = plan(node, target=target, session=session)
    assert result.certificate is CertificateScope.FAMILY
    assert not changes and not session.node_values
    assert set(result.bindings) == {"people"}
    match result.scene.body:
        case discord_scene.ComponentsV2(children=children):
            assert isinstance(children[0], discord_scene.EntitySelect)
            assert children[0].default_values == (ADA,)
        case discord_scene.ClassicMessage(rows=rows):
            assert isinstance(rows[0].controls[0], discord_scene.EntitySelect)
            assert rows[0].controls[0].default_values == (ADA,)
        case html_scene.HtmlBody(children=children):
            control = children[0]
            assert isinstance(control, html_scene.HtmlElement)
            assert html_scene.HtmlAttribute(html_scene.HtmlAttributeName.VALUE, ADA.encode()) in control.attributes
        case slack_scene.SlackMessage(blocks=blocks) | slack_scene.SlackHomeView(blocks=blocks):
            assert isinstance(blocks[0], slack_scene.SlackActions)
            control = blocks[0].elements[0]
            assert isinstance(control, slack_scene.SlackSelect)
            assert control.kind == slack_scene.SlackSelectKind.USERS
            assert control.initial_values == ("1",)
    await result.bindings["people"].handler(
        EntitySelectionEvent(Actor("reader"), Mock(spec=ActionResponder), values=(GRACE,), context=None)
    )
    assert len(changes) == 1
    assert (changes[0].selected, changes[0].added, changes[0].removed) == ((GRACE,), (GRACE,), (ADA,))
    assert not session.node_values


@pytest.mark.parametrize("target", TARGETS[3:], ids=lambda target: target.id)
async def test_slack_role_fallback_dispatches_typed_entities(target: Target[Any, Any, Any, Any]) -> None:
    role = EntityRef(EntityKind.ROLE, "reviewer")
    received: list[ui.EntityEvent] = []

    async def changed(event: ui.EntityEvent) -> None:
        received.append(event)

    node = ui.paginated(
        ui.entity_picker(
            ui.entity_choice(role, "Reviewer"),
            key="roles",
            entity_type=EntityType.ROLE,
            on_change=changed,
        ),
        key="r",
        title="R",
    )
    result = plan(node, target=target)
    block = result.scene.body.blocks[0]
    assert isinstance(block, slack_scene.SlackActions)
    control = block.elements[0]
    assert isinstance(control, slack_scene.SlackSelect)
    assert control.kind == slack_scene.SlackSelectKind.STATIC
    await result.bindings["roles"].handler(
        SelectionEvent(Actor("reader"), Mock(spec=ActionResponder), values=(role.encode(),), context=None)
    )
    assert received[0].selected == (role,)
