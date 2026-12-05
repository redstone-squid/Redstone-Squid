"""Matrix tables, and choices laid out in rows of buttons or a fallback menu."""

from typing import Any, cast, override

import pytest

import squid_ui as sl
import squid_ui.ext.discord
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.palette import ActionStyle
from squid_ui.planning.allocation import AllocationSnapshot
from squid_ui.planning.composition import CertificateScope
from squid_ui.runtime import PresentationState
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.selectors import query, select
from tests.support.planning import retained_allocation

TARGET = squid_ui.ext.discord.DISCORD_V2_DPY27


def _row(*keys: str, label: str | None = None, **options: Any) -> sl.semantic.ChoiceRow:
    return sl.choice_row(*(sl.choice(key.title(), key=key, **options) for key in keys), label=label)


def _rows(*sizes: int) -> tuple[sl.semantic.ChoiceRow, ...]:
    start = 0
    rows = []
    for size in sizes:
        rows.append(_row(*(f"c{index}" for index in range(start, start + size))))
        start += size
    return tuple(rows)


async def _change(_event: sl.ChoiceEvent) -> None: ...


def _press() -> sl.PressEvent:
    return sl.PressEvent(sl.interactions.Actor("7"), cast(sl.interactions.ActionResponder, object()), context=None)


def _buttons(result: sl.planning.PlanResult[Any]) -> list[discord_scene.Button]:
    return [match.node for match in query(result.scene, select(discord_scene.Button)).all()]


def test_explicit_matrix_table_is_dense_and_authoritative() -> None:
    table = sl.table(
        sl.columns(sl.column("Name"), sl.column("Value")),
        sl.table_row("Alpha", "1"),
        sl.table_row("Beta", "2"),
        key="stats",
        display=sl.semantic.TableDisplay.MATRIX,
    )

    result = sl.planning.plan(table, target=TARGET)
    text = query(result.scene, select(discord_scene.Text)).all()[0].node.content

    assert text.splitlines()[1].split() == ["Name", "Value"]
    assert "-+-" not in text
    assert isinstance(retained_allocation(result).source, AllocationSnapshot)
    assert any(selection == "matrix" for _, selection in result.report.selected_offers)


async def test_rows_become_button_rows_that_report_the_pressed_choice() -> None:
    seen: list[sl.ChoiceEvent] = []

    async def change(event: sl.ChoiceEvent) -> None:
        seen.append(event)

    node = sl.choices(
        _row("a", "b"), _row("c", "d", "e"), _row("blocked", available=False), key="board", on_change=change
    )
    result = sl.planning.plan(node, target=TARGET)
    rows = [match.node for match in query(result.scene, select(discord_scene.Row)).all()]
    buttons = _buttons(result)

    assert [len(row.items) for row in rows] == [2, 3, 1]
    assert [button.action for button in buttons][:2] == ["board.a", "board.b"]
    assert buttons[-1].disabled
    await result.bindings[buttons[0].action].handler(_press())
    assert seen[0].selected == ("a",)


async def test_buttons_toggle_within_the_selection_bounds() -> None:
    seen: list[tuple[str, ...]] = []

    async def change(event: sl.ChoiceEvent) -> None:
        seen.append(event.selected)

    def plan(selection: tuple[str, ...], minimum: int) -> sl.planning.PlanResult[Any]:
        node = sl.choices(
            _row("a", "b", "c"), key="board", selection=selection, minimum=minimum, maximum=2, on_change=change
        )
        return sl.planning.plan(node, target=TARGET)

    def buttons(result: sl.planning.PlanResult[Any]) -> dict[str, discord_scene.Button]:
        return {button.action: button for button in _buttons(result)}

    picked = plan(("a",), minimum=0)
    assert buttons(picked)["board.a"].style is ActionStyle.PRIMARY
    assert buttons(picked)["board.b"].style is ActionStyle.SECONDARY
    await picked.bindings["board.a"].handler(_press())
    await picked.bindings["board.b"].handler(_press())
    assert seen == [(), ("a", "b")]

    full = buttons(plan(("a", "b"), minimum=0))
    assert full["board.c"].disabled and not full["board.a"].disabled
    assert buttons(plan(("a",), minimum=1))["board.a"].disabled


@pytest.mark.parametrize(
    ("rows", "scene_type", "pages"),
    [
        (_rows(5, 5), discord_scene.Button, 1),
        (_rows(6), discord_scene.Select, 1),
        (_rows(6, 6, 6, 6, 6), discord_scene.Select, 2),
    ],
)
def test_rows_choose_a_legal_strategy(rows: tuple[sl.semantic.ChoiceRow, ...], scene_type: type, pages: int) -> None:
    result = sl.planning.plan(sl.choices(*rows, key="board", on_change=_change), target=TARGET)

    assert query(result.scene, select(scene_type)).exists()
    assert result.certificate is CertificateScope.FAMILY
    if pages > 1:
        picker = query(result.scene, select(discord_scene.Select)).all()[0].node
        assert 1 <= len(picker.options) <= 25
        assert result.scene.pagers[0].pages == pages


def test_changed_rows_recompute_the_shared_representation() -> None:
    session = PresentationState()
    first = sl.planning.plan(sl.choices(*_rows(6), key="board", on_change=_change), target=TARGET, session=session)
    session.apply_updates(first.session_updates)

    second = sl.planning.plan(sl.choices(*_rows(5), key="board", on_change=_change), target=TARGET, session=session)

    assert query(second.scene, "scene.Button").exists()
    assert retained_allocation(second).identity != retained_allocation(first).identity


async def test_menu_fallback_names_options_by_row_and_lists_only_available_ones() -> None:
    seen: list[sl.ChoiceEvent] = []

    async def change(event: sl.ChoiceEvent) -> None:
        seen.append(event)

    node = sl.choices(
        sl.choice_row(*(sl.choice(str(seat), key=f"a{seat}") for seat in range(1, 7)), label="A"),
        sl.choice_row(sl.choice("1", key="b1", available=False), label="B"),
        key="board",
        on_change=change,
    )
    result = sl.planning.plan(node, target=TARGET)
    picker = query(result.scene, select(discord_scene.Select)).all()[0].node

    assert [(option.label, option.value) for option in picker.options][:2] == [("A · 1", "a1"), ("A · 2", "a2")]
    assert "b1" not in [option.value for option in picker.options]
    await result.bindings[picker.action].handler(
        sl.SelectionEvent(
            sl.interactions.Actor("7"), cast(sl.interactions.ActionResponder, object()), values=("a3",), context=None
        )
    )
    assert seen[0].selected == ("a3",)


def test_authoring_rejects_mixed_entries_and_duplicate_keys() -> None:
    with pytest.raises(TypeError, match="choices or choice rows"):
        sl.choices(sl.choice("A", key="a"), _row("b"), key="board", on_change=_change)
    with pytest.raises(ValueError, match="unique"):
        sl.choices(_row("a"), _row("a"), key="board", on_change=_change)
    with pytest.raises(ValueError, match="exactly the choices"):
        sl.semantic.Choices("board", (), sl.semantic.Controlled((), _change), rows=_rows(1))


def test_rowed_choices_namespace_their_key_inside_a_component_boundary() -> None:
    class Child(sl.Component[ComponentsV2Target]):
        @override
        def render(self):
            return sl.choices(*_rows(2), key="board", on_change=_change)

    class Parent(sl.Component[ComponentsV2Target]):
        def __init__(self) -> None:
            self.child = Child()

        @override
        def render(self):
            return self.child.keyed("child")

    result = sl.planning.plan(render_component_tree(Parent()).nodes[0], target=TARGET)

    assert {"child.board.c0", "child.board.c1"} <= set(result.bindings)


@pytest.mark.parametrize("base", list(sl.Tone))
def test_custom_roles_use_the_base_button_style(base: sl.Tone) -> None:
    def document(tone: sl.Tone | sl.Role) -> sl.semantic.Choices:
        return sl.choices(_row("pick", tone=tone), key="board", on_change=_change)

    builtin = sl.planning.plan(document(base), target=TARGET)
    custom = sl.planning.plan(document(sl.Role("app.custom", base)), target=TARGET)
    assert custom.scene == builtin.scene
