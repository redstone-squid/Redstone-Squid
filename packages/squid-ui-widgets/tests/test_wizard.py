"""Branching Wizard behaviour through ComponentDriver and RouteDriver."""

import pytest

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_reactivity import transaction
from squid_ui import testing as engine
from squid_ui.authoring.semantic import FormTrigger
from squid_ui_widgets import REVIEW_STEP
from squid_ui_widgets import testing as wt
from squid_ui_widgets.machines.wizard import Wizard as WizardMachine


def _form(title: str, key: str) -> ui.forms.FormSpec:
    return ui.forms.FormSpec(title, (ui.forms.TextField(key=key, label=key.title()),))


def _steps(answers: widgets.WizardAnswers):
    yield widgets.WizardStep("kind", "Kind", _form("Choose kind", "kind"))
    if answers.get("kind", {}).get("kind") == "advanced":
        yield widgets.WizardStep("detail", "Detail", _form("Add detail", "detail"))
    yield widgets.WizardStep("review", "Review", ui.paragraph("Review answers"))


def test_branch_flip_retains_orphans_but_finish_collects_only_live_steps() -> None:
    wizard = WizardMachine("Build", _steps)
    state = wizard.transition(wizard.initial_state, "submit:kind", submitted={"kind": "advanced"})
    state = wizard.transition(state, "submit:detail", submitted={"detail": "kept"})
    assert state.current == "review"

    state = wizard.transition(state, "back")
    state = wizard.transition(state, "back")
    state = wizard.transition(state, "submit:kind", submitted={"kind": "basic"})

    assert state.current == "review"
    assert {answer.step for answer in state.answers} == {"kind", "detail"}
    assert wizard.live_answers(state) == {"kind": {"kind": "basic"}}

    state = wizard.transition(state, "back")
    state = wizard.transition(state, "submit:kind", submitted={"kind": "advanced"})
    assert state.current == "detail"
    harness = wt.driving(widgets.Wizard("Build", _steps, initial_state=state))

    assert engine.find(harness.nodes, FormTrigger).spec.prefill == {"detail": "kept"}


async def test_the_last_form_finishes_once_with_the_live_answers() -> None:
    completed: list[widgets.WizardAnswers] = []

    async def finish(_event: widgets.TransitionEvent[widgets.WizardState], answers: widgets.WizardAnswers) -> None:
        completed.append(answers)

    harness = wt.driving(
        widgets.Wizard("One", (widgets.WizardStep("name", "Name", _form("Name", "name")),), on_finish=finish)
    )

    await harness.submit("wizard.name", {"name": "Ada"})

    assert harness.state.complete
    assert completed == [{"name": {"name": "Ada"}}]


def _review_steps(answers: widgets.WizardAnswers):
    yield widgets.WizardStep("name", "Name", _form("Name", "name"))
    yield widgets.WizardStep("kind", "Kind", _form("Kind", "kind"))
    if answers.get("kind", {}).get("kind") == "advanced":
        yield widgets.WizardStep("detail", "Detail", _form("Detail", "detail"))


def _answer(wizard: WizardMachine, state: widgets.WizardState, step: str, value: str) -> widgets.WizardState:
    return wizard.transition(state, f"submit:{step}", submitted={step: value})


def test_a_jumped_edit_returns_to_review_rather_than_marching_on() -> None:
    wizard = WizardMachine("Build", _review_steps, review=True)
    state = _answer(wizard, wizard.initial_state, "name", "Ada")
    before_kind = state
    state = _answer(wizard, state, "kind", "basic")
    assert wizard.restore_answers(state, before_kind.answers) == before_kind

    state = wizard.transition(state, "goto:name")
    assert state.current == "name"
    assert state.reviewing

    state = _answer(wizard, state, "name", "Grace")
    assert state.current == REVIEW_STEP
    assert wizard.live_answers(state)["name"] == {"name": "Grace"}

    state = _answer(wizard, wizard.transition(state, "goto:kind"), "kind", "advanced")
    assert state.current == "detail"
    assert wizard.transition(state, "finish") == state


async def test_finishing_from_the_review_screen_happens_once() -> None:
    completed: list[widgets.WizardAnswers] = []

    async def finish(_event: widgets.TransitionEvent[widgets.WizardState], answers: widgets.WizardAnswers) -> None:
        completed.append(dict(answers))

    wizard = widgets.Wizard(
        "One", (widgets.WizardStep("name", "Name", _form("Name", "name")),), review=True, on_finish=finish
    )
    harness = wt.driving(wizard)

    await harness.submit("wizard.name", {"name": "Ada"})

    assert harness.state.current == REVIEW_STEP
    assert not harness.state.complete

    await harness.press("wizard.finish")

    assert harness.state.complete
    assert completed == [{"name": {"name": "Ada"}}]


async def test_finish_failure_rolls_back_answers_and_allows_retry() -> None:
    fail = True
    observed: list[widgets.WizardState] = []

    async def finish(event: widgets.TransitionEvent[widgets.WizardState], answers: widgets.WizardAnswers) -> None:
        assert answers == {"name": {"name": "Ada"}}
        assert wizard.machine_state == event.state
        observed.append(event.state)
        if fail:
            raise RuntimeError("save failed")

    wizard = widgets.Wizard("One", (widgets.WizardStep("name", "Name", _form("Name", "name")),), on_finish=finish)
    harness = wt.driving(wizard)
    initial = wizard.machine_state

    with pytest.raises(RuntimeError, match="save failed"), transaction():
        await harness.submit("wizard.name", {"name": "Ada"})

    assert wizard.machine_state == initial
    assert not harness.finished
    fail = False
    with transaction():
        await harness.submit("wizard.name", {"name": "Ada"})

    assert wizard.machine_state.complete
    assert len(observed) == 2
