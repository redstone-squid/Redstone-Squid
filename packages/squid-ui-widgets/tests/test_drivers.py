"""Run one state machine through ComponentDriver and RouteDriver.

The machine asks for controls without choosing how events reach it. ComponentDriver
attaches handlers to those controls; RouteDriver asks the host to encode transitions
in routing IDs.
This probe isolates that wiring from the behavior of individual widgets.
"""

from collections.abc import Mapping
from typing import override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.routing import RouteRef
from squid_ui_widgets import testing as wt
from squid_ui_widgets.drivers import FormPresentingMachine


def _form() -> ui.forms.FormSpec:
    return ui.forms.FormSpec("Value", (ui.forms.TextField(key="value", label="Value"),))


class Echo(ui.Component[ComponentsV2Target]):
    """A component a machine may embed in its content."""

    @override
    def render(self) -> ui.LayoutNode:
        return ui.paragraph("embedded")


class Probe:
    """Request a button, picker, and form from either driver."""

    key = "probe"

    def __init__(self, *, embed: bool = False, picker_available: bool = True) -> None:
        self.picker_available = picker_available
        self.child = Echo() if embed else None

    @property
    def initial_state(self) -> widgets.TabsState:
        return widgets.TabsState("start")

    def render(
        self,
        state: widgets.TabsState,
        controls: widgets.MachineControls[ComponentsV2Target],
    ) -> ui.DocumentLike[ComponentsV2Target]:
        content = controls.content([self.child] if self.child is not None else [ui.paragraph(state.selected)])
        trigger = controls.form(_form(), "edit", key="probe.edit", label="Edit")
        return ui.stack(
            *content,
            ui.actions(
                controls.action("Go", "go", key="probe.go"),
                trigger,
                key="probe.actions",
                overflow="menu",
            ),
            controls.choices(
                (ui.semantic.Choice("one", "One"), ui.semantic.Choice("two", "Two")),
                "pick",
                key="probe.pick",
                selected=("one",),
                minimum=1,
                maximum=1,
                placeholder="Pick a value",
                available=self.picker_available,
            ),
        )

    def transition(
        self,
        state: widgets.TabsState,
        action: str,
        *,
        values: tuple[str, ...] = (),
        submitted: Mapping[str, object] | None = None,
    ) -> widgets.TabsState:
        if action == "go":
            return widgets.TabsState("went")
        if action == "pick":
            return widgets.TabsState(values[0] if values else state.selected)
        if action == "edit" and submitted is not None:
            return widgets.TabsState(str(submitted["value"]))
        return state


class TestRoutePhases:
    def test_a_button_encodes_the_state_its_press_will_produce(self) -> None:
        """The `next` phase computes the result before the button is pressed.

        No user input is needed, so RouteDriver can encode the resulting state in the ID.
        A host can decode that state after a restart and render it directly.
        """
        route = wt.routed(Probe()).route_for("go")

        assert route.phase == "next"
        assert route.state == widgets.TabsState("went")


class TestComponentDriverWiring:
    async def test_on_change_sees_the_transition_and_the_action_that_caused_it(self) -> None:
        seen: list[widgets.TransitionEvent[widgets.TabsState]] = []

        async def changed(event: widgets.TransitionEvent[widgets.TabsState]) -> None:
            seen.append(event)

        harness = wt.mounted(Probe(), on_change=changed)

        await harness.press("probe.go")

        assert [(event.action, event.previous, event.state) for event in seen] == [
            ("go", widgets.TabsState("start"), widgets.TabsState("went"))
        ]

    async def test_a_selection_carries_its_values_into_the_transition(self) -> None:
        harness = wt.mounted(Probe())

        await harness.choose("probe.pick", "two")

        assert harness.state == widgets.TabsState("two")


class TestRouteDriverTransition:
    def test_it_applies_a_submission_the_same_way(self) -> None:
        driver: widgets.RouteDriver[widgets.TabsState, ComponentsV2Target] = widgets.RouteDriver(
            lambda request: RouteRef(request.action)
        )
        machine = Probe()

        settled = driver.transition(machine, machine.initial_state, "edit", submitted={"value": "typed"})

        assert settled == widgets.TabsState("typed")


class TestFormPresentingMachine:
    def test_a_machine_that_answers_an_action_with_a_form_is_recognised_structurally(self) -> None:
        """`Editor` resolves nested sections through this shape rather than through an optional
        method on every machine, so the check has to be a runtime protocol."""
        editor = widgets.Editor("Edit", (widgets.EditorSection.from_form("value", "Value", _form()),))

        assert isinstance(editor, FormPresentingMachine)
        assert not isinstance(Probe(), FormPresentingMachine)
