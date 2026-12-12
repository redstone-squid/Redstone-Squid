"""How `actions` lays out actions, links, toggles, and forms on each target.

Before toggles and forms could join `actions`, each one took a row of its own, and links
moved behind the actions. These tests pin the order and row sharing that replaced that.
"""

from typing import Any

import pytest

import squid_ui as sl
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui.authoring.semantic import ControlOverflow
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.interactions import ActionEvent, SubmitEvent, forms
from squid_ui.planning.target import AdapterProfile

V2 = components_v2_target(AdapterProfile(DiscordAdapter, "tests.actions", ">=1"))


async def _ignore(_event: object) -> None: ...


CLASSIC = classic_target(AdapterProfile(DiscordAdapter, "tests.actions", ">=1"))
FORM = forms.FormSpec("Edit page", (forms.TextField("Name", "name"),))


async def _pressed(_event: ActionEvent) -> None: ...


async def _submitted(_event: SubmitEvent) -> None: ...


def _mixed(*, overflow: ControlOverflow = ControlOverflow.WRAP) -> sl.LayoutNode:
    return sl.actions(
        sl.action("Save", _pressed, key="save"),
        sl.toggle("Alerts", key="alerts", on_change=_ignore),
        sl.form_trigger("Edit", FORM, key="edit", on_submit=_submitted),
        sl.link("Docs", "https://example.invalid/docs", key="docs"),
        key="actions",
        overflow=overflow,
    )


def _v2_rows(node: sl.LayoutNode) -> list[list[str | None]]:
    body = sl.planning.plan(node, target=V2).scene.body
    assert isinstance(body, discord_scene.ComponentsV2)
    return [_labels(child.items) for child in body.children if isinstance(child, discord_scene.Row)]


def _labels(items: tuple[object, ...]) -> list[str | None]:
    return [getattr(item, "label", None) for item in items]


def test_mixed_controls_share_one_row_in_author_order() -> None:
    assert _v2_rows(_mixed()) == [["Save", "Alerts: Off", "Edit", "Docs"]]


def test_more_than_five_buttons_wrap_onto_a_second_row() -> None:
    rows = _v2_rows(
        sl.actions(
            *(sl.action(f"A{index}", _pressed, key=f"a{index}") for index in range(4)),
            sl.toggle("Alerts", key="alerts", on_change=_ignore),
            sl.form_trigger("Edit", FORM, key="edit", on_submit=_submitted),
            key="actions",
            overflow="menu",
        )
    )

    assert rows == [["A0", "A1", "A2", "A3", "Alerts: Off"], ["Edit"]]


def test_folding_into_a_menu_keeps_toggles_and_forms_as_buttons() -> None:
    body = sl.planning.plan(_mixed(overflow=ControlOverflow.MENU_FIRST), target=V2).scene.body
    assert isinstance(body, discord_scene.ComponentsV2)

    menus = [child for child in body.children if isinstance(child, discord_scene.Select)]
    rows = [_labels(child.items) for child in body.children if isinstance(child, discord_scene.Row)]
    assert [[option.label for option in menu.options] for menu in menus] == [["Save"]]
    assert rows == [["Alerts: Off"], ["Edit"], ["Docs"]]


@pytest.mark.parametrize("target", [V2, CLASSIC])
def test_a_fixed_row_rejects_six_buttons(target: Any) -> None:
    row = sl.action_row(*(sl.action(f"A{i}", _pressed, key=f"a{i}") for i in range(6)))
    with pytest.raises(sl.LayoutError):
        sl.planning.plan(row, target=target)
