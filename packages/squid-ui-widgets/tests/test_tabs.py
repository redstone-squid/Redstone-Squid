"""Tabs: one strip, one selected body, and the shape the strip takes as it grows."""

from typing import override

import pytest

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_reactivity.transactions import transaction
from squid_ui import testing as engine
from squid_ui.authoring.semantic import Choices
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.runtime import ComponentRuntime
from squid_ui.selectors import index_tree, query, select
from squid_ui_widgets import testing as wt


class Screen(ui.Component[ComponentsV2Target]):
    def __init__(self, name: str) -> None:
        self.name = name

    @override
    def render(self):
        return ui.paragraph(f"screen: {self.name}")


def _settings() -> widgets.Tabs:
    return widgets.Tabs(
        [
            widgets.Tab("general", "General", ui.paragraph("general body")),
            widgets.Tab("privacy", "Privacy", ui.paragraph("privacy body")),
        ],
        key="settings",
        title="Settings",
    )


async def test_selecting_a_tab_swaps_the_body_and_nothing_else() -> None:
    harness = wt.driving(_settings())

    assert "general body" in harness.texts()
    assert "privacy body" not in harness.texts()

    await harness.press("settings.privacy")

    assert harness.state == widgets.TabsState("privacy")
    assert "privacy body" in harness.texts()
    assert "general body" not in harness.texts()


async def test_a_strip_too_wide_for_buttons_becomes_one_picker_over_every_tab() -> None:
    """Tabs uses a picker above five tabs; that picker must retain every destination."""
    many = widgets.Tabs(
        [widgets.Tab(str(index), f"Tab {index}", ui.paragraph(str(index))) for index in range(6)], key="many"
    )
    harness = wt.driving(many)

    picker = engine.find(harness.nodes, Choices, key="many")

    assert len(picker.choices) == 6
    assert [choice.key for choice in picker.choices] == [str(index) for index in range(6)]

    await harness.choose("many", "4")

    assert harness.state == widgets.TabsState("4")


async def test_only_the_selected_tab_embeds_its_component() -> None:
    """Only the selected body should render, while the strip retains all destinations."""
    harness = wt.driving(
        widgets.Tabs(
            [widgets.Tab("one", "One", Screen("one")), widgets.Tab("two", "Two", Screen("two"))], key="screens"
        )
    )

    assert "screen: one" in harness.texts()
    assert "screen: two" not in harness.texts()
    assert {control.key for control in engine.find_all(harness.nodes, ui.semantic.Action)} == {
        "screens.one",
        "screens.two",
    }


def test_the_router_shell_encodes_the_next_state_for_a_small_strip() -> None:
    small = widgets.machines.Tabs([widgets.Tab("one", "One", "one"), widgets.Tab("two", "Two", "two")], key="tabs")

    render = wt.routed(small)

    assert render.route_for("select:two") == widgets.TransitionRoute("select:two", widgets.TabsState("two"), "next")
    assert len(render.route_ids()) == 2


def test_a_custom_picker_encodes_the_current_tab_for_the_router() -> None:
    """The selection arrives with the interaction, so its route carries the input state."""
    tabs = widgets.machines.Tabs(
        [widgets.Tab("one", "One", "first"), widgets.Tab("two", "Two", "second")],
        key="tabs",
        layout=lambda view: ui.stack(*view.content, view.menu()),
    )
    render = wt.routed(tabs)
    assert render.route_for("select") == widgets.TransitionRoute("select", widgets.TabsState("one"), "input")


async def test_components_keep_independent_state_and_notify_their_own_callback() -> None:
    seen: list[tuple[widgets.TabsState, widgets.TabsState]] = []

    async def changed(event: widgets.TransitionEvent[widgets.TabsState]) -> None:
        seen.append((event.previous, event.state))

    entries = (widgets.Tab("one", "One", "first"), widgets.Tab("two", "Two", "second"))
    first = widgets.Tabs(entries, key="tabs", on_change=changed)
    second = widgets.Tabs(entries, key="tabs")
    await wt.driving(first).press("tabs.two")

    assert first.machine_state == widgets.TabsState("two")
    assert second.machine_state == widgets.TabsState("one")
    assert seen == [(widgets.TabsState("one"), widgets.TabsState("two"))]


def test_explicit_state_overrides_initial_tab_without_changing_machine_default() -> None:
    tabs = widgets.Tabs(
        (widgets.Tab("one", "One", "first"), widgets.Tab("two", "Two", "second")),
        key="tabs",
        initial="one",
        initial_state=widgets.TabsState("two"),
    )
    assert wt.driving(tabs).texts() == ["second"]
    assert tabs.machine.initial_state == widgets.TabsState("one")
    rebuilt = widgets.Tabs(tabs.machine.tabs[:1], key="tabs", initial_state=tabs.machine_state)
    assert rebuilt.machine_state == widgets.TabsState("one")


async def test_callback_failure_rolls_back_selection_in_a_host_transaction() -> None:
    async def failed(event: widgets.TransitionEvent[widgets.TabsState]) -> None:
        assert event.state == widgets.TabsState("two")
        raise ValueError("save failed")

    tabs = widgets.Tabs(
        (widgets.Tab("one", "One", "first"), widgets.Tab("two", "Two", "second")), key="tabs", on_change=failed
    )
    harness = wt.driving(tabs)
    with pytest.raises(ValueError, match="save failed"), transaction():
        await harness.press("tabs.two")
    assert tabs.machine_state == widgets.TabsState("one")


async def test_shared_child_keeps_its_namespace_when_tab_and_position_change() -> None:
    child = Screen("shared")
    tabs = widgets.Tabs(
        (
            widgets.Tab("first", "First", child),
            widgets.Tab("second", "Second", (ui.paragraph("Before"), child)),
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
        active = engine.find(harness.nodes, ui.semantic.Action, key=f"settings.{selected}")
        inactive = engine.find(harness.nodes, ui.semantic.Action, key=f"settings.{other}")
        assert active.emphasis is ui.semantic.Emphasis.STRONG
        assert not active.available
        assert inactive.emphasis is ui.semantic.Emphasis.NORMAL
        assert inactive.available
        await harness.press(f"settings.{other}")


async def test_focus_reveals_content_without_overriding_later_selection() -> None:
    tabs = _settings()
    focusable: ui.Focusable[str] = tabs
    assert isinstance(tabs, ui.Focusable)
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
    assert tabs.machine_state == widgets.TabsState("privacy")


def test_focus_does_not_invoke_action_callbacks() -> None:
    async def changed(event: widgets.TransitionEvent[widgets.TabsState]) -> None:
        pytest.fail("focus is not a user action")

    tabs = widgets.Tabs(
        (widgets.Tab("one", "One", "first"), widgets.Tab("two", "Two", "second")), key="tabs", on_change=changed
    )
    tabs.focus("two")
    assert tabs.machine_state == widgets.TabsState("two")
