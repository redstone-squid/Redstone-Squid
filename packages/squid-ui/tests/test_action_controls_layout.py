"""How `actions` lays out actions, links, toggles, and forms on each target.

Before toggles and forms could join `actions`, each one took a row of its own, and links
moved behind the actions. These tests pin the order and row sharing that replaced that.
"""

from typing import Any, override

import pytest

import squid_ui as sl
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui.authoring.semantic import ControlOverflow
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.slack import scene as slack_scene
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.interactions import ActionEvent, SubmitEvent, forms
from squid_ui.planning.adapter import AdapterProfile
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.testing import keys

V2 = components_v2_target(AdapterProfile(DiscordAdapter, "tests.actions", ">=1"))


async def _ignore(_event: object) -> None: ...


CLASSIC = classic_target(AdapterProfile(DiscordAdapter, "tests.actions", ">=1"))
SLACK = squid_ui.ext.slack.message_target(adapter=AdapterProfile(SlackAdapter, "tests.actions", ">=1"))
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


def test_classic_messages_share_the_row_too() -> None:
    body = sl.planning.plan(_mixed(), target=CLASSIC).scene.body
    assert isinstance(body, discord_scene.ClassicMessage)
    assert [_labels(row.controls) for row in body.rows] == [["Save", "Alerts: Off", "Edit", "Docs"]]


def test_nested_toggles_and_forms_keep_their_bindings() -> None:
    result = sl.planning.plan(_mixed(), target=V2)

    assert {"save", "alerts", "edit"} <= set(result.bindings)
    assert set(result.form_bindings) == {"edit"}


def test_a_control_group_starts_its_own_row() -> None:
    rows = _v2_rows(
        sl.stack(
            sl.action_row(sl.action("Back", _pressed, key="back")),
            sl.action_row(
                sl.action("Undo", _pressed, key="undo"),
                sl.action("Redo", _pressed, key="redo"),
                key="history",
            ),
            sl.action_row(sl.toggle("Alerts", key="alerts", on_change=_ignore)),
        )
    )

    assert rows == [["Back"], ["Undo", "Redo"], ["Alerts: Off"]]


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


def test_html_places_the_toggle_and_form_inside_the_actions() -> None:
    planned = sl.planning.plan(_mixed(), target=squid_ui.ext.html.target())
    html = squid_ui.ext.html.Renderer().draw(planned.scene, plan=planned)

    nav = html[html.index("<nav") : html.index("</nav>")]
    assert 'data-squid-action="alerts"' in nav
    assert "Alerts: Off" in nav
    assert "<form" in nav
    assert nav.index("Save") < nav.index("Alerts") < nav.index("Edit") < nav.index("Docs")


def test_slack_shows_one_button_per_control_and_no_form_fields() -> None:
    result = sl.planning.plan(_mixed(), target=SLACK)

    actions = [block for block in result.scene.body.blocks if isinstance(block, slack_scene.SlackActions)]
    assert len(actions) == 1
    buttons = [element for element in actions[0].elements if isinstance(element, slack_scene.SlackButton)]
    assert len(buttons) == len(actions[0].elements)
    assert [button.label.content for button in buttons] == ["Save", "Alerts: Off", "Edit", "Docs"]


@pytest.mark.parametrize("target", [V2, CLASSIC])
def test_a_fixed_row_rejects_six_buttons(target: Any) -> None:
    row = sl.action_row(*(sl.action(f"A{i}", _pressed, key=f"a{i}") for i in range(6)))
    with pytest.raises(sl.LayoutError):
        sl.planning.plan(row, target=target)


def test_empty_fixed_row_uses_no_space() -> None:
    assert _v2_rows(sl.stack(sl.paragraph("Body"), sl.action_row())) == []


class _Preferences(sl.Component):
    @override
    def render(self) -> sl.LayoutNode:
        return sl.actions(
            sl.toggle("Alerts", key="alerts", on_change=_ignore),
            sl.form_trigger("Edit", FORM, key="edit", on_submit=_submitted),
            key="actions",
            overflow="menu",
        )


class _TwoPreferences(sl.Component):
    def __init__(self) -> None:
        self.first, self.second = _Preferences(), _Preferences()

    @override
    def render(self) -> sl.LayoutNode:
        return sl.section(self.first.keyed("first"), self.second.keyed("second"))


def test_embedded_components_scope_their_nested_toggle_and_form_keys() -> None:
    tree = render_component_tree(_TwoPreferences())

    nested = [key for key in keys(tree.nodes) if key.endswith((".alerts", ".edit"))]
    assert len(nested) == len(set(nested)) == 4
