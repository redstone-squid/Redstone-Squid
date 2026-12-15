"""Tabs: one strip, one selected body, and the shape the strip takes as it grows."""

from typing import override

import pytest

import squid_ui as sl
import squid_ui_widgets as sp
from squid_reactivity.transactions import transaction
from squid_ui import testing as engine
from squid_ui.authoring.semantic import Choices
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.runtime import ComponentRuntime
from squid_ui.selectors import index_tree, query, select
from squid_ui_widgets import testing as wt


class Screen(sl.Component[ComponentsV2Target]):
    def __init__(self, name: str) -> None:
        self.name = name

    @override
    def render(self):
        return sl.paragraph(f"screen: {self.name}")


def _settings() -> sp.Tabs:
    return sp.Tabs(
        [
            sp.Tab("general", "General", sl.paragraph("general body")),
            sp.Tab("privacy", "Privacy", sl.paragraph("privacy body")),
        ],
        key="settings",
        title="Settings",
    )


async def test_selecting_a_tab_swaps_the_body_and_nothing_else() -> None:
    harness = wt.driving(_settings())

    assert "general body" in harness.texts()
    assert "privacy body" not in harness.texts()

    await harness.press("settings.privacy")

    assert harness.state == sp.TabsState("privacy")
    assert "privacy body" in harness.texts()
    assert "general body" not in harness.texts()


async def test_a_strip_too_wide_for_buttons_becomes_one_picker_over_every_tab() -> None:
    """Tabs uses a picker above five tabs; that picker must retain every destination."""
    many = sp.Tabs([sp.Tab(str(index), f"Tab {index}", sl.paragraph(str(index))) for index in range(6)], key="many")
    harness = wt.driving(many)

    picker = engine.find(harness.nodes, Choices, key="many")

    assert len(picker.choices) == 6
    assert [choice.key for choice in picker.choices] == [str(index) for index in range(6)]

    await harness.choose("many", "4")

    assert harness.state == sp.TabsState("4")


async def test_only_the_selected_tab_embeds_its_component() -> None:
    """Only the selected body should render, while the strip retains all destinations."""
    harness = wt.driving(
        sp.Tabs([sp.Tab("one", "One", Screen("one")), sp.Tab("two", "Two", Screen("two"))], key="screens")
    )

    assert "screen: one" in harness.texts()
    assert "screen: two" not in harness.texts()
    assert {control.key for control in engine.find_all(harness.nodes, sl.semantic.Action)} == {
        "screens.one",
        "screens.two",
    }


def test_the_router_shell_encodes_the_next_state_for_a_small_strip() -> None:
    small = sp.machines.Tabs([sp.Tab("one", "One", "one"), sp.Tab("two", "Two", "two")], key="tabs")

    render = wt.routed(small)

    assert render.route_for("select:two") == sp.TransitionRoute("select:two", sp.TabsState("two"), "next")
    assert len(render.route_ids()) == 2


def test_a_custom_picker_encodes_the_current_tab_for_the_router() -> None:
    """The selection arrives with the interaction, so its route carries the input state."""
    tabs = sp.machines.Tabs(
        [sp.Tab("one", "One", "first"), sp.Tab("two", "Two", "second")],
        key="tabs",
        layout=lambda view: sl.stack(*view.content, view.menu()),
    )
    render = wt.routed(tabs)
    assert render.route_for("select") == sp.TransitionRoute("select", sp.TabsState("one"), "input")


async def test_components_keep_independent_state_and_notify_their_own_callback() -> None:
    seen: list[tuple[sp.TabsState, sp.TabsState]] = []

    async def changed(event: sp.TransitionEvent[sp.TabsState]) -> None:
        seen.append((event.previous, event.state))

    entries = (sp.Tab("one", "One", "first"), sp.Tab("two", "Two", "second"))
    first = sp.Tabs(entries, key="tabs", on_change=changed)
    second = sp.Tabs(entries, key="tabs")
    await wt.driving(first).press("tabs.two")

    assert first.machine_state == sp.TabsState("two")
    assert second.machine_state == sp.TabsState("one")
    assert seen == [(sp.TabsState("one"), sp.TabsState("two"))]


def test_explicit_state_overrides_initial_tab_without_changing_machine_default() -> None:
    tabs = sp.Tabs(
        (sp.Tab("one", "One", "first"), sp.Tab("two", "Two", "second")),
        key="tabs",
        initial="one",
        initial_state=sp.TabsState("two"),
    )
    assert wt.driving(tabs).texts() == ["second"]
    assert tabs.machine.initial_state == sp.TabsState("one")
    rebuilt = sp.Tabs(tabs.machine.tabs[:1], key="tabs", initial_state=tabs.machine_state)
    assert rebuilt.machine_state == sp.TabsState("one")


async def test_callback_failure_rolls_back_selection_in_a_host_transaction() -> None:
    async def failed(event: sp.TransitionEvent[sp.TabsState]) -> None:
        assert event.state == sp.TabsState("two")
        raise ValueError("save failed")

    tabs = sp.Tabs((sp.Tab("one", "One", "first"), sp.Tab("two", "Two", "second")), key="tabs", on_change=failed)
    harness = wt.driving(tabs)
    with pytest.raises(ValueError, match="save failed"), transaction():
        await harness.press("tabs.two")
    assert tabs.machine_state == sp.TabsState("one")


async def test_shared_child_keeps_its_namespace_when_tab_and_position_change() -> None:
    child = Screen("shared")
    tabs = sp.Tabs(
        (
            sp.Tab("first", "First", child),
            sp.Tab("second", "Second", (sl.paragraph("Before"), child)),
        ),
        key="tabs",
    )
    runtime = ComponentRuntime(tabs)
    before_render = runtime.prepare()
    before = before_render.tree
    runtime.commit(before_render)
    child_placement = query(index_tree(before), select(child)).one().qualified_key

    await wt.driving(tabs).press("tabs.second")
    after_render = runtime.prepare(reuse_committed=True)
    after = after_render.tree
    runtime.commit(after_render)

    assert query(index_tree(after), select(child)).one().qualified_key == child_placement
    assert "Before" in engine.texts(after.nodes)
    assert "screen: shared" in engine.texts(after.nodes)

    await wt.driving(tabs).press("tabs.first")
    restored = runtime.prepare(reuse_committed=True).tree
    assert query(index_tree(restored), select(child)).one().qualified_key == child_placement


async def test_active_button_tab_is_emphasized_and_inactive_tabs_are_available() -> None:
    harness = wt.driving(_settings())
    for selected, other in (("general", "privacy"), ("privacy", "general")):
        active = engine.find(harness.nodes, sl.semantic.Action, key=f"settings.{selected}")
        inactive = engine.find(harness.nodes, sl.semantic.Action, key=f"settings.{other}")
        assert active.emphasis is sl.semantic.Emphasis.STRONG
        assert not active.available
        assert inactive.emphasis is sl.semantic.Emphasis.NORMAL
        assert inactive.available
        await harness.press(f"settings.{other}")


async def test_focus_reveals_content_without_overriding_later_selection() -> None:
    tabs = _settings()
    focusable: sl.Focusable[str] = tabs
    assert isinstance(tabs, sl.Focusable)
    assert focusable.focus_targets() == frozenset({"general", "privacy"})
    focusable.focus("privacy")
    harness = wt.driving(tabs)
    assert "privacy body" in harness.texts()
    await harness.press("settings.general")
    assert "general body" in harness.texts()
    focusable.focus("privacy")
    assert "privacy body" in wt.driving(tabs).texts()
    with pytest.raises(ValueError, match="Unavailable tab"):
        focusable.focus("missing")
    assert tabs.machine_state == sp.TabsState("privacy")


def test_focus_does_not_invoke_action_callbacks() -> None:
    async def changed(event: sp.TransitionEvent[sp.TabsState]) -> None:
        pytest.fail("focus is not a user action")

    tabs = sp.Tabs((sp.Tab("one", "One", "first"), sp.Tab("two", "Two", "second")), key="tabs", on_change=changed)
    tabs.focus("two")
    assert tabs.machine_state == sp.TabsState("two")
