"""Run one state machine through ComponentDriver and RouteDriver.

The machine asks for controls without choosing how events reach it. ComponentDriver
attaches handlers to those controls; RouteDriver asks the host to encode transitions
in routing IDs.
This probe isolates that wiring from the behavior of individual widgets.
"""

from collections.abc import Mapping
from typing import override

import squid_ui as sl
import squid_ui_widgets as sp
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui_widgets import testing as wt
from squid_ui_widgets.drivers import FormPresentingMachine


def _form() -> sl.forms.FormSpec:
    return sl.forms.FormSpec("Value", (sl.forms.TextField(key="value", label="Value"),))


class Echo(sl.Component[ComponentsV2Target]):
    """A component a machine may embed in its content."""

    @override
    def render(self) -> sl.LayoutNode:
        return sl.paragraph("embedded")


class Probe:
    """Request a button, picker, and form from either driver."""

    key = "probe"

    def __init__(self, *, embed: bool = False, picker_available: bool = True) -> None:
        self.picker_available = picker_available
        self.child = Echo() if embed else None

    @property
    def initial_state(self) -> sp.TabsState:
        return sp.TabsState("start")

    def render(
        self,
        state: sp.TabsState,
        controls: sp.MachineControls[ComponentsV2Target],
    ) -> sl.DocumentLike[ComponentsV2Target]:
        content = controls.content([self.child] if self.child is not None else [sl.paragraph(state.selected)])
        trigger = controls.form(_form(), "edit", key="probe.edit", label="Edit")
        return sl.stack(
            *content,
            sl.actions(
                controls.action("Go", "go", key="probe.go"),
                trigger,
                key="probe.actions",
                overflow="menu",
            ),
            controls.choices(
                (sl.semantic.Choice("one", "One"), sl.semantic.Choice("two", "Two")),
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
        state: sp.TabsState,
        action: str,
        *,
        values: tuple[str, ...] = (),
        submitted: Mapping[str, object] | None = None,
    ) -> sp.TabsState:
        if action == "go":
            return sp.TabsState("went")
        if action == "pick":
            return sp.TabsState(values[0] if values else state.selected)
        if action == "edit" and submitted is not None:
            return sp.TabsState(str(submitted["value"]))
        return state


class TestRoutePhases:
    def test_a_button_encodes_the_state_its_press_will_produce(self) -> None:
        """The `next` phase computes the result before the button is pressed.

        No user input is needed, so RouteDriver can encode the resulting state in the ID.
        A host can decode that state after a restart and render it directly.
        """
        route = wt.routed(Probe()).route_for("go")

        assert route.phase == "next"
        assert route.state == sp.TabsState("went")


class TestComponentDriverWiring:
    async def test_on_change_sees_the_transition_and_the_action_that_caused_it(self) -> None:
        seen: list[sp.TransitionEvent[sp.TabsState]] = []

        async def changed(event: sp.TransitionEvent[sp.TabsState]) -> None:
            seen.append(event)

        harness = wt.mounted(Probe(), on_change=changed)

        await harness.press("probe.go")

        assert [(event.action, event.previous, event.state) for event in seen] == [
            ("go", sp.TabsState("start"), sp.TabsState("went"))
        ]

    async def test_a_selection_carries_its_values_into_the_transition(self) -> None:
        harness = wt.mounted(Probe())

        await harness.choose("probe.pick", "two")

        assert harness.state == sp.TabsState("two")


class TestRouteDriverTransition:
    def test_it_applies_a_submission_the_same_way(self) -> None:
        driver: sp.RouteDriver[sp.TabsState, ComponentsV2Target] = sp.RouteDriver(lambda request: request.action)
        machine = Probe()

        settled = driver.transition(machine, machine.initial_state, "edit", submitted={"value": "typed"})

        assert settled == sp.TabsState("typed")


class TestFormPresentingMachine:
    def test_a_machine_that_answers_an_action_with_a_form_is_recognised_structurally(self) -> None:
        """`Editor` resolves nested sections through this shape rather than through an optional
        method on every machine, so the check has to be a runtime protocol."""
        editor = sp.Editor("Edit", (sp.EditorSection.from_form("value", "Value", _form()),))

        assert isinstance(editor, FormPresentingMachine)
        assert not isinstance(Probe(), FormPresentingMachine)
