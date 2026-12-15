"""Item selection and layout pagination retain independent state and visible bindings."""

from typing import Any
from unittest.mock import Mock

import pytest

import squid_ui as ui
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui import scene
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.interactions import ActionResponder, Actor, PressEvent, SelectionEvent
from squid_ui.pages import PagePosition
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.target import AdapterProfile, Target
from squid_ui.presentation_state import PresentationState

DISCORD = AdapterProfile(DiscordAdapter, "items.discord", "1")
SLACK = AdapterProfile(SlackAdapter, "items.slack", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(DISCORD),
    classic_target(DISCORD),
    squid_ui.ext.html.target(),
    squid_ui.ext.slack.message_target(adapter=SLACK),
    squid_ui.ext.slack.home_target(adapter=SLACK),
]


async def untouched(event: ui.PressEvent) -> None:
    pytest.fail("planning invoked item content")


def catalogue() -> ui.semantic.Items:
    return ui.items(
        *(
            ui.item(
                f"Item {key}",
                ui.paragraph(f"Detail {key}"),
                ui.actions(
                    ui.action(f"Action {key}", untouched, key=f"action-{key}"), key=f"actions-{key}", overflow="menu"
                ),
                key=key,
                summary=f"Summary {key}",
            )
            for key in ("a", "b")
        ),
        key="catalog",
    )


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
async def test_opening_and_closing_an_item_restores_its_overview_page(target: Target[Any, Any, Any, Any]) -> None:
    session = PresentationState()
    node = catalogue()
    options = CompositionOptions(automatic=True, partitions={OccurrenceId(("root", "catalog")): (1, 2)})
    overview = plan(
        node, target=target, composition=options, session=session, positions={"catalog.items": PagePosition(page=1)}
    )
    assert not session.node_values and not session.cursors
    assert "catalog.focus" in overview.bindings
    assert "__cursor_previous.catalog.items" in overview.bindings
    assert "action-a" not in overview.bindings and "action-b" not in overview.bindings
    assert "Summary b" in scene.Codec.dumps(overview.scene)
    assert "Summary a" not in scene.Codec.dumps(overview.scene)
    session.apply_updates(overview.session_updates)
    remembered = session.cursor("catalog.items")
    await overview.bindings["catalog.focus"].handler(
        SelectionEvent(Actor("reader"), Mock(spec=ActionResponder), values=("b",), context=None)
    )
    opened = plan(node, target=target, session=session)
    assert "action-b" in opened.bindings and "action-a" not in opened.bindings
    assert "catalog.back" in opened.bindings and "catalog.focus" not in opened.bindings
    assert "Detail b" in scene.Codec.dumps(opened.scene)
    session.apply_updates(opened.session_updates)
    assert session.cursor("catalog.items") == remembered
    await opened.bindings["catalog.back"].handler(PressEvent(Actor("reader"), Mock(spec=ActionResponder), context=None))
    returned = plan(node, target=target, composition=options, session=session)
    assert returned.scene.pagers[0].page == 1
    assert "Summary b" in scene.Codec.dumps(returned.scene)
    assert "action-b" not in returned.bindings
