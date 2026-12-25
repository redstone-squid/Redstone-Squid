"""How `actions` lays out actions, links, toggles, and forms on each target.

Before toggles and forms could join `actions`, each one took a row of its own, and links
moved behind the actions. These tests pin the order and row sharing that replaced that.
"""

from typing import Any

import pytest

import squid_ui as ui
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui.authoring.semantic import ControlOverflow
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.interactions import ActionEvent, SubmitEvent, forms
from squid_ui.planning.target import AdapterProfile
from squid_ui.routing import RouteRef

V2 = components_v2_target(AdapterProfile(DiscordAdapter, "tests.actions", ">=1"))


async def _ignore(_event: object) -> None: ...


CLASSIC = classic_target(AdapterProfile(DiscordAdapter, "tests.actions", ">=1"))
FORM = forms.FormSpec("Edit page", (forms.TextField("Name", "name"),))


async def _pressed(_event: ActionEvent) -> None: ...


async def _submitted(_event: SubmitEvent) -> None: ...


def _mixed(*, overflow: ControlOverflow = ControlOverflow.WRAP) -> ui.LayoutNode:
    return ui.actions(
        ui.action("Save", _pressed, key="save"),
        ui.toggle("Alerts", key="alerts", on_change=_ignore),
        ui.form_trigger("Edit", FORM, key="edit", on_submit=_submitted),
        ui.link("Docs", "https://example.invalid/docs", key="docs"),
        key="actions",
        overflow=overflow,
    )


def _v2_rows(node: ui.LayoutNode) -> list[list[str | None]]:
    body = ui.planning.plan(node, target=V2).scene.body
    assert isinstance(body, discord_scene.ComponentsV2)
    return [_labels(child.items) for child in body.children if isinstance(child, discord_scene.Row)]


def _labels(items: tuple[object, ...]) -> list[str | None]:
    return [getattr(item, "label", None) for item in items]


def test_mixed_controls_share_one_row_in_author_order() -> None:
    assert _v2_rows(_mixed()) == [["Save", "Alerts: Off", "Edit", "Docs"]]


def test_more_than_five_buttons_wrap_onto_a_second_row() -> None:
    rows = _v2_rows(
        ui.actions(
            *(ui.action(f"A{index}", _pressed, key=f"a{index}") for index in range(4)),
            ui.toggle("Alerts", key="alerts", on_change=_ignore),
            ui.form_trigger("Edit", FORM, key="edit", on_submit=_submitted),
            key="actions",
            overflow="menu",
        )
    )

    assert rows == [["A0", "A1", "A2", "A3", "Alerts: Off"], ["Edit"]]


def test_folding_into_a_menu_keeps_toggles_and_forms_as_buttons() -> None:
    body = ui.planning.plan(_mixed(overflow=ControlOverflow.MENU_FIRST), target=V2).scene.body
    assert isinstance(body, discord_scene.ComponentsV2)

    menus = [child for child in body.children if isinstance(child, discord_scene.Select)]
    rows = [_labels(child.items) for child in body.children if isinstance(child, discord_scene.Row)]
    assert [[option.label for option in menu.options] for menu in menus] == [["Save"]]
    assert rows == [["Alerts: Off"], ["Edit"], ["Docs"]]


@pytest.mark.parametrize("target", [V2, CLASSIC])
def test_a_fixed_row_rejects_six_buttons(target: Any) -> None:
    row = ui.action_row(*(ui.action(f"A{i}", _pressed, key=f"a{i}") for i in range(6)))
    with pytest.raises(ui.LayoutError):
        ui.planning.plan(row, target=target)


def test_controls_keep_their_emoji_as_buttons_and_menu_options() -> None:
    async def picked(_event: ui.ChoiceEvent) -> None: ...

    body = ui.planning.plan(
        ui.stack(
            ui.action_row(
                ui.action("Save", _pressed, key="save", emoji="1️⃣"),
                ui.toggle("Alerts", key="alerts", on_change=_ignore, emoji="2️⃣"),
                ui.form_trigger("Edit", FORM, key="edit", on_submit=_submitted, emoji="3️⃣"),
                ui.link("Docs", "https://example.invalid/docs", key="docs", emoji="4️⃣"),
                ui.action("Open", RouteRef("test.open"), key="open", emoji="5️⃣"),
            ),
            ui.actions(ui.action("Fold", _pressed, key="fold", emoji="6️⃣"), key="menu", overflow="menu_first"),
            ui.choices(ui.choice("Door", key="door", emoji="7️⃣"), key="kind", on_change=picked),
        ),
        target=V2,
    ).scene.body
    assert isinstance(body, discord_scene.ComponentsV2)

    shown = []
    for child in body.children:
        match child:
            case discord_scene.Row(items=items) | discord_scene.Select(options=items):
                shown.extend(getattr(item, "emoji", None) for item in items)
            case _:
                pytest.fail(f"unexpected {child!r}")
    assert [emoji and emoji.name for emoji in shown] == ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣"]


@pytest.mark.parametrize(("count", "folds"), [(1, False), (2, True), (8, True), (9, False)])
def test_secondary_actions_fold_into_a_menu_that_fits(count: int, folds: bool) -> None:
    secondary = [ui.link(f"More {n}", "https://example.invalid", key=f"more-{n}") for n in range(count)]
    node = ui.actions(ui.action("Save", _pressed, key="save"), key="actions", overflow="wrap", more=secondary)

    body = ui.planning.plan(node, target=V2).scene.body
    assert isinstance(body, discord_scene.ComponentsV2)
    [first, *rest] = [item for row in body.children if isinstance(row, discord_scene.Row) for item in row.items]
    assert isinstance(first, discord_scene.Button)
    if folds:
        [menu] = rest
        assert isinstance(menu, discord_scene.OverflowMenu)
        assert [label for _, items in menu.outline for label, _ in items] == [f"More {n}" for n in range(count)]
    else:
        assert _labels(tuple(rest)) == [f"More {n}" for n in range(count)]


def test_secondary_groups_keep_their_titles_and_order() -> None:
    def link(name: str) -> ui.semantic.Link:
        return ui.link(name, "https://example.invalid", key=name)

    node = ui.actions(
        key="actions",
        overflow="wrap",
        more=(link("a"), link("b"), ui.action_group(), ui.action_group(link("c"), label="Danger"), link("d")),
    )

    body = ui.planning.plan(node, target=V2).scene.body
    assert isinstance(body, discord_scene.ComponentsV2)
    [row] = body.children
    assert isinstance(row, discord_scene.Row)
    [menu] = row.items
    assert isinstance(menu, discord_scene.OverflowMenu)
    assert [(label, [name for name, _ in items]) for label, items in menu.outline] == [
        (None, ["a", "b"]),
        ("Danger", ["c"]),
        (None, ["d"]),
    ]
