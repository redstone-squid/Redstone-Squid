"""Native Discord controls retain exact structure and callback ownership in regions."""

from typing import Any

import pytest

import squid_ui as ui
import squid_ui.ext.html
from squid_ui import scene
from squid_ui.content.emoji import Emoji
from squid_ui.content.entity import EntityKind, EntityRef, EntityType
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.primitives import nodes as native
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.planning.target import AdapterProfile, Target
from squid_ui.selectors import query, select
from tests.support.planning import retained_allocation

ADAPTER = AdapterProfile(DiscordAdapter, "native-controls.discord", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [components_v2_target(ADAPTER), classic_target(ADAPTER)]


async def untouched(event: ui.PressEvent) -> None:
    pytest.fail("planning invoked a native callback")


def rows(body: scene.Body) -> tuple[tuple[discord_scene.Node, ...], ...]:
    match body:
        case discord_scene.ComponentsV2(children=children):
            return tuple(child.items for child in children if isinstance(child, discord_scene.Row))
        case discord_scene.ClassicMessage(rows=controls):
            return tuple(row.controls for row in controls)
        case _:
            pytest.fail("expected a Discord scene")


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_native_rows_preserve_keys_emoji_and_routed_controls(target: Target[Any, Any, Any, Any]) -> None:
    controls = native.Row(
        (
            native.Button(None, untouched, "emoji", emoji=Emoji("✅")),
            native.RoutedButton("Route", "test.route", disabled=True),
            native.LinkButton("Docs", "https://example.com", disabled=True),
        )
    )
    result = plan(ui.paginated(controls, key="r", title="R"), target=target, strict=True)
    assert result.certificate is CertificateScope.FAMILY
    assert set(result.bindings) == {"emoji"}
    assert result.bindings["emoji"].handler is untouched
    rendered = rows(result.scene.body)
    assert len(rendered) == 1 and len(rendered[0]) == 3
    button, route, link = rendered[0]
    assert isinstance(button, discord_scene.Button) and button.emoji is not None
    assert isinstance(route, discord_scene.RoutedButton) and route.route_id == "test.route" and route.disabled
    assert isinstance(link, discord_scene.Link) and link.url == "https://example.com" and link.disabled


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_exact_rows_cannot_be_repacked_but_control_groups_can(target: Target[Any, Any, Any, Any]) -> None:
    buttons = tuple(native.Button(str(index), untouched, str(index)) for index in range(6))
    with pytest.raises(CompositionInfeasibleError):
        plan(ui.paginated(native.Row(buttons), key="r", title="R"), target=target)
    with pytest.raises(CompositionInfeasibleError):
        plan(ui.paginated(native.Row(()), key="r", title="R"), target=target)
    result = plan(ui.paginated(native.ControlGroup(buttons), key="r", title="R"), target=target)
    assert [len(row) for row in rows(result.scene.body)] == [5, 1]


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_native_bindings_only_exist_on_their_visible_page(target: Target[Any, Any, Any, Any]) -> None:
    node = ui.paginated(
        native.Row((native.Button("First", untouched, "first"),)),
        native.Row((native.Button("Second", untouched, "second"),)),
        key="r",
        title="R",
    )
    region = OccurrenceId(("root", "r"))
    result = plan(node, target=target, composition=CompositionOptions(automatic=True, partitions={region: (1, 2)}))
    assert result.certificate is CertificateScope.FAMILY
    assert "first" in retained_allocation(result).select({region: 0}).bindings
    assert "second" not in retained_allocation(result).select({region: 0}).bindings
    assert "second" in retained_allocation(result).select({region: 1}).bindings
    assert "first" not in retained_allocation(result).select({region: 1}).bindings


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_native_selectors_preserve_defaults_and_callbacks(target: Target[Any, Any, Any, Any]) -> None:
    async def choose(event: ui.SelectionEvent) -> None:
        pytest.fail("planning selected an option")

    async def entities(event: ui.EntitySelectionEvent) -> None:
        pytest.fail("planning selected an entity")

    choices = native.SelectMenu(
        (native.Option("One", "1", default=True), native.Option("Two", "2")), choose, "choices", min_values=0
    )
    people = native.EntitySelect(
        EntityType.USER, entities, "people", default_values=(EntityRef(EntityKind.USER, 123),), disabled=True
    )
    result = plan(ui.paginated(choices, people, key="r", title="R"), target=target)
    assert result.bindings["choices"].handler is choose
    assert result.bindings["people"].handler is entities
    selected = query(result.scene, select(discord_scene.Select)).one().node
    entity = query(result.scene, select(discord_scene.EntitySelect)).one().node
    assert selected.options[0].default and selected.min_values == 0
    assert entity.default_values == people.default_values and entity.disabled
