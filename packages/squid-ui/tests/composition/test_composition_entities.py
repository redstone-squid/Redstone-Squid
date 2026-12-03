"""Entity discovery preserves ownership, defaults and each target's native limits."""

from dataclasses import replace
from typing import Any
from unittest.mock import Mock

import pytest

import squid_ui as sl
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui.content.entity import ConversationType, EntityKind, EntityRef, EntityType
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.html import scene as html_scene
from squid_ui.ext.slack import scene as slack_scene
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.interactions import ActionResponder, Actor, EntitySelectionEvent, SelectionEvent
from squid_ui.planning import (
    CompositionInfeasibleError,
    CompositionOptions,
    CompositionUnsupportedError,
    OccurrenceId,
    plan,
)
from squid_ui.planning.adapter import AdapterProfile
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.target import Target
from squid_ui.presentation_state import PresentationState
from tests.support.planning import retained_allocation


async def _ignore(_event: object) -> None: ...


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
    changes: list[sl.EntityEvent] = []

    async def changed(event: sl.EntityEvent) -> None:
        changes.append(event)

    session = PresentationState()
    node = sl.paginated(
        sl.entity_picker(key="people", entity_type=EntityType.USER, selection=(ADA,), on_change=changed),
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
    received: list[sl.EntityEvent] = []

    async def changed(event: sl.EntityEvent) -> None:
        received.append(event)

    node = sl.paginated(
        sl.entity_picker(
            sl.entity_choice(role, "Reviewer"),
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


@pytest.mark.parametrize("target", TARGETS[3:], ids=lambda target: target.id)
def test_slack_missing_native_family_has_a_specific_diagnostic(target: Target[Any, Any, Any, Any]) -> None:
    node = sl.paginated(
        sl.entity_picker(key="roles", entity_type=EntityType.ROLE, on_change=_ignore), key="r", title="R"
    )
    with pytest.raises(CompositionUnsupportedError) as caught:
        plan(node, target=target)
    assert "Slack role discovery" in str(caught.value.diagnostics.violations)


@pytest.mark.parametrize("target", [*TARGETS[:2], *TARGETS[3:]], ids=lambda target: target.id)
def test_native_entity_cardinality_obeys_reduced_limits(target: Target[Any, Any, Any, Any]) -> None:
    node = sl.paginated(
        sl.entity_picker(key="people", entity_type=EntityType.USER, maximum=2, on_change=_ignore), key="r", title="R"
    )
    limited = replace(
        target, limits=replace(target.limits, components=replace(target.limits.components, select_options=1))
    )
    with pytest.raises(CompositionInfeasibleError):
        plan(node, target=limited)


@pytest.mark.parametrize("target", TARGETS[3:], ids=lambda target: target.id)
def test_slack_conversation_filters_survive_shared_composition(target: Target[Any, Any, Any, Any]) -> None:
    filters = (ConversationType.WORKSPACE_PUBLIC, ConversationType.DIRECT)
    node = sl.paginated(
        sl.entity_picker(
            key="rooms", entity_type=EntityType.CONVERSATION, conversation_types=filters, on_change=_ignore
        ),
        key="r",
        title="R",
    )
    result = plan(node, target=target)
    assert isinstance(result.scene.body.blocks[0], slack_scene.SlackActions)
    selector = result.scene.body.blocks[0].elements[0]
    assert isinstance(selector, slack_scene.SlackSelect)
    assert selector.kind == slack_scene.SlackSelectKind.CONVERSATIONS
    assert selector.conversation_types == filters


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_hidden_entity_picker_has_no_binding(target: Target[Any, Any, Any, Any]) -> None:
    node = sl.paginated(
        sl.paragraph("body", key="text"),
        sl.entity_picker(key="people", entity_type=EntityType.USER, on_change=_ignore),
        key="r",
        title="R",
    )
    region = OccurrenceId(("root", "r"))
    result = plan(node, target=target, composition=CompositionOptions(automatic=True, partitions={region: (1, 2)}))
    assert "people" not in result.bindings
    assert result.certificate is CertificateScope.FAMILY
    assert "people" in retained_allocation(result).select({region: 1}).bindings
