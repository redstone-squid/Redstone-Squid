"""Matrix tables, and choices laid out in rows of buttons or a fallback menu."""

from typing import Any, cast

import squid_ui as sl
import squid_ui.ext.discord
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.palette import ActionStyle
from squid_ui.selectors import query, select

TARGET = squid_ui.ext.discord.DISCORD_V2_DPY27


def _row(*keys: str, label: str | None = None, **options: Any) -> sl.semantic.ChoiceRow:
    return sl.choice_row(*(sl.choice(key.title(), key=key, **options) for key in keys), label=label)


def _press() -> sl.PressEvent:
    return sl.PressEvent(sl.interactions.Actor("7"), cast(sl.interactions.ActionResponder, object()), context=None)


def _buttons(result: sl.planning.PlanResult[Any]) -> list[discord_scene.Button]:
    return [match.node for match in query(result.scene, select(discord_scene.Button)).all()]


async def test_buttons_toggle_within_the_selection_bounds() -> None:
    seen: list[tuple[str, ...]] = []

    async def change(event: sl.ChoiceEvent) -> None:
        seen.append(event.selected)

    guard = sl.guards.once()
    pick = sl.command(change, guard=guard, mode=sl.interactions.ActionMode.IMMEDIATE)

    def plan(selection: tuple[str, ...], minimum: int) -> sl.planning.PlanResult[Any]:
        node = sl.choices(
            _row("a", "b", "c"), key="board", selection=selection, minimum=minimum, maximum=2, on_change=pick
        )
        return sl.planning.plan(node, target=TARGET)

    def buttons(result: sl.planning.PlanResult[Any]) -> dict[str, discord_scene.Button]:
        return {button.action: button for button in _buttons(result)}

    picked = plan(("a",), minimum=0)
    binding = picked.bindings["board.a"]
    assert binding.guard is guard
    assert binding.guard_path is not None and binding.guard_path == picked.bindings["board.b"].guard_path
    assert binding.mode == buttons(picked)["board.a"].mode == sl.interactions.ActionMode.IMMEDIATE
    assert buttons(picked)["board.a"].style is ActionStyle.PRIMARY
    assert buttons(picked)["board.b"].style is ActionStyle.SECONDARY
    await picked.bindings["board.a"].handler(_press())
    await picked.bindings["board.b"].handler(_press())
    assert seen == [(), ("a", "b")]

    full = buttons(plan(("a", "b"), minimum=0))
    assert full["board.c"].disabled and not full["board.a"].disabled
    assert buttons(plan(("a",), minimum=1))["board.a"].disabled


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
