"""One-way decisions through ComponentDriver and RouteDriver."""

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui import testing as engine
from squid_ui.authoring.semantic import Action, Status
from squid_ui_widgets import testing as wt


def _decision(*, layout: widgets.DecisionLayout | None = None) -> widgets.Decision:
    return widgets.Decision(
        ui.paragraph("Delete this build?"),
        (
            widgets.DecisionOption("delete", "Delete", ui.Tone.DANGER, ui.semantic.Emphasis.STRONG),
            widgets.DecisionOption("keep", "Keep"),
        ),
        key="delete-build",
        layout=layout,
    )


def test_choosing_settles_the_decision_and_later_transitions_are_noops() -> None:
    machine = _decision()

    decided = machine.transition(machine.initial_state, "choose:delete")
    repeated = machine.transition(decided, "choose:keep")

    assert decided == widgets.DecisionState("delete")
    assert repeated is decided, "a settled decision returns the same state, not an equal one"


async def test_the_handler_receives_the_chosen_option_and_the_finish_action_ends_the_shell() -> None:
    seen: list[tuple[str, widgets.DecisionState]] = []

    def layout(controls: widgets.DecisionControls) -> ui.DocumentLike:
        if controls.selected is not None:
            return ui.paragraph(controls.selected.label)
        return ui.action_row(controls.choose("keep"), controls.choose("delete"))

    async def decided(event: widgets.TransitionEvent[widgets.DecisionState], key: str) -> None:
        seen.append((key, event.state))

    harness = wt.driving(_decision(layout=layout).build_component(on_decide=decided, finish_on={"delete"}))
    assert harness.labels() == ["Keep", "Delete"]
    late = harness.control("delete-build.keep")

    await harness.press("delete-build.delete")
    await late.on_trigger(engine.press_event(responder=harness.responder))

    assert harness.responder.acknowledged == 1
    assert harness.texts() == ["Delete"]
    assert harness.state == widgets.DecisionState("delete")
    assert seen == [("delete", widgets.DecisionState("delete"))]
    assert harness.finished


async def test_confirm_wires_two_options_and_carries_the_tone_it_was_given() -> None:
    """Check semantic tone and option order; adapters test platform button styles."""
    seen: list[str] = []

    async def record(event: widgets.TransitionEvent[widgets.DecisionState]) -> None:
        seen.append(event.action)

    harness = wt.driving(widgets.confirm("Proceed?", on_confirm=record, on_cancel=record, tone=ui.Tone.DANGER))

    assert harness.labels() == ["Confirm", "Cancel"]
    assert harness.control("confirm.confirm").tone is ui.Tone.DANGER

    await harness.press("confirm.confirm")

    assert seen == ["choose:confirm"]
    assert not engine.find_all(harness.nodes, Action)
    assert engine.find_all(harness.nodes, Status)


def test_the_router_shell_encodes_a_serializable_decision_state() -> None:
    render = wt.routed(_decision())

    assert render.route_for("choose:delete").state == widgets.DecisionState("delete")
    assert render.route_for("choose:delete").phase == "next"


def test_the_component_shell_renders_the_prompt_and_both_options_available() -> None:
    harness = wt.mounted(_decision())

    assert harness.texts() == ["Delete this build?"]
    assert harness.labels() == ["Delete", "Keep"]
    assert all(control.available for control in engine.find_all(harness.nodes, Action))
    assert engine.find_all(harness.nodes, Status) == (), "no verdict before one is chosen"
