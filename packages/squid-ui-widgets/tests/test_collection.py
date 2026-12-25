"""Ordered collection changes, identity retention, bounds, and routed forms."""

from collections.abc import Mapping

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui import testing as engine
from squid_ui.authoring.semantic import Action, Choices, FormTrigger
from squid_ui.content.text import NEUTRAL, Text, TextLike
from squid_ui.routing import RouteRef
from squid_ui_widgets import testing as wt


def _form() -> ui.forms.FormSpec:
    return ui.forms.FormSpec("Entry", (ui.forms.TextField(key="name", label="Name"),))


def _editor(*, minimum: int = 0, maximum: int | None = None, window_size: int = 25) -> widgets.CollectionEditor:
    return widgets.CollectionEditor(
        "Links",
        create=_form(),
        label=lambda values: str(values["name"]),
        minimum=minimum,
        maximum=maximum,
        window_size=window_size,
    )


async def test_add_appends_a_minted_entry_and_reports_the_full_ordered_collection() -> None:
    changes: list[tuple[Mapping[str, object], ...]] = []

    async def changed(
        _event: widgets.TransitionEvent[widgets.CollectionState], values: tuple[Mapping[str, object], ...]
    ) -> None:
        changes.append(values)

    harness = wt.driving(_editor().build_component(on_change=changed))

    await harness.submit("collection.add", {"name": "OpenAI"})

    assert harness.state == widgets.CollectionState((widgets.CollectionEntry("1", (("name", "OpenAI"),)),), "1")
    assert tuple(dict(value) for value in changes[-1]) == ({"name": "OpenAI"},)


async def test_edit_prefills_and_retains_the_entry_identity() -> None:
    editor = _editor()
    component = editor.build_component(initial=editor.initial_from(({"name": "Old"},)))
    component.machine_state = editor.transition(component.machine_state, "select", values=("1",))
    harness = wt.driving(component)

    key = f"collection.{harness.state.entry_action('edit')}"
    prefill = engine.find(harness.nodes, FormTrigger, key=key).spec.prefill

    await harness.submit(key, {"name": "New"})

    assert prefill == {"name": "Old"}, "the form opens on the selected entry's current values"
    assert harness.state.entries == (widgets.CollectionEntry("1", (("name", "New"),)),)


def test_remove_and_add_are_gated_by_minimum_and_maximum() -> None:
    editor = _editor(minimum=1, maximum=1)
    state = editor.initial_from(({"name": "Only"},))
    selected = editor.transition(state, "select", values=("1",))

    assert editor.transition(selected, selected.entry_action("remove")) is selected
    assert editor.transition(selected, "add", submitted={"name": "Extra"}) is selected
    assert editor.form_for(selected, "add") is None

    harness = wt.driving(editor.build_component(initial=selected))

    assert not engine.find(harness.nodes, Action, key="collection.add").available
    assert not engine.find(harness.nodes, Action, key=f"collection.{selected.entry_action('remove')}").available


def test_reorder_moves_the_selected_entry_up_and_down() -> None:
    editor = _editor()
    state = editor.initial_from(({"name": "A"}, {"name": "B"}, {"name": "C"}))
    state = editor.transition(state, "select", values=("2",))

    up = editor.transition(state, state.entry_action("up"))
    down = editor.transition(up, up.entry_action("down"))

    assert [entry.key for entry in up.entries] == ["2", "1", "3"]
    assert down == state


def test_window_pages_past_twenty_five_and_clamps_after_removal() -> None:
    editor = _editor(window_size=25)
    state = editor.initial_from({"name": f"Entry {index}"} for index in range(26))

    second = editor.transition(state, "page:next")

    assert second.page == 1
    harness = wt.driving(editor.build_component(initial=second))
    picker = engine.find_all(harness.nodes, Choices)[0]

    assert [choice.label for choice in picker.choices] == [ui.plain("Entry 25")]


def test_errors_report_invalid_initial_cardinality() -> None:
    editor = _editor(minimum=2, maximum=3)

    assert _english(editor.errors(editor.initial_state)) == ("Add at least 2 entries.",)
    too_many = editor.initial_from({"name": str(index)} for index in range(4))
    assert _english(editor.errors(too_many)) == ("Keep no more than 3 entries.",)


def test_custom_identity_and_routed_form_parity() -> None:
    editor = widgets.CollectionEditor(
        "Links",
        create=_form(),
        label=lambda values: str(values["name"]),
        identity=lambda values: str(values["name"]).casefold(),
    )
    state = editor.initial_from(({"name": "Docs"},))
    state = editor.transition(state, "select", values=("docs",))
    render = wt.routed(editor, state)

    edit = state.entry_action("edit")
    assert editor.form_for(state, edit) is not None
    assert isinstance(engine.find(render.nodes, Action, key=f"collection.{edit}").destination, RouteRef)
    assert render.route_for(edit) == widgets.TransitionRoute(edit, state, "input")


async def test_old_collection_picker_keeps_its_window_after_a_page_turn() -> None:
    editor = _editor(window_size=2)
    state = editor.initial_from({"name": str(index)} for index in range(4))
    harness = wt.mounted(editor, initial=state)
    rendered = wt.routed(editor, state)
    route = next(route for route in rendered.routes if route.action.startswith("select_window:"))
    await harness.press("collection.next")
    selected = editor.transition(harness.state, route.action, values=("1",))
    assert selected.selected == "1"
    assert selected.page == 1


def test_collection_reordering_rejects_an_old_window_submission() -> None:
    editor = _editor(window_size=2)
    state = editor.initial_from({"name": str(index)} for index in range(4))
    state = editor.transition(state, "select", values=("1",))
    route = next(route for route in wt.routed(editor, state).routes if route.action.startswith("select_window:"))
    reordered = editor.transition(state, state.entry_action("down"))
    assert editor.transition(reordered, route.action, values=("2",)) == reordered


def test_collection_removal_clamps_before_the_next_page_turn() -> None:
    editor = _editor(window_size=2)
    state = editor.initial_from({"name": str(index)} for index in range(3))
    state = editor.transition(state, "page:next")
    state = editor.transition(state, "select", values=("3",))
    removed = editor.transition(state, state.entry_action("remove"))
    assert removed.page == 0
    assert removed.selected is None
    assert len(removed.entries) == 2


def _english(messages: tuple[TextLike, ...]) -> tuple[str, ...]:
    """Resolve validation messages to their English text."""
    return tuple(Text(message).document(NEUTRAL).content for message in messages)
