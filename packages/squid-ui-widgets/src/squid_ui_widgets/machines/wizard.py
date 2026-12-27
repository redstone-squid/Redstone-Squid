"""Pure transitions and content for branching forms."""

from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from squid_ui.authoring.semantic import (
    Action,
    ControlOverflow,
    DocumentLike,
    FormTrigger,
    LayoutNode,
    Tone,
)
from squid_ui.content.text import Text, TextLike
from squid_ui.factories import actions as build_actions
from squid_ui.factories import field, fields, heading, note, stack
from squid_ui.interactions.forms import Form, FormField, FormLike, FormSpec
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._content import ContentLike, answer_text, normalize_content, require_key
from squid_ui_widgets.drivers import FormValues, MachineControls, TransitionEvent

REVIEW_STEP = "@review"
"""The reserved `WizardState.current` value naming the review screen rather than a step."""


@dataclass(frozen=True, slots=True)
class WizardAnswer:
    """One retained step submission stored as key/value pairs.

    Values may be arbitrary objects; a routed host must supply a suitable state codec.
    """

    step: str
    values: tuple[tuple[str, object], ...]


@dataclass(frozen=True, slots=True)
class WizardReview[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """A final screen that shows every answer and lets the reader jump back to one."""

    label: TextLike | None = None
    """Heading and control wording for the review destination; `None` uses chrome."""
    summarize: Callable[[WizardAnswers], ContentLike[RenderTargetT, ContextT]] | None = None
    """Replace the default per-step rows with content of your own."""
    note: TextLike | None = None
    """Shown just above Finish, for example to say that finishing cannot be undone."""


@dataclass(frozen=True, slots=True)
class WizardState:
    """Current step and retained answers, including answers to hidden branches.

    current is REVIEW_STEP while showing review. reviewing stays true during an edit
    opened from review so completing or backing out of that edit returns to review.
    """

    current: str
    answers: tuple[WizardAnswer, ...] = ()
    complete: bool = False
    reviewing: bool = False


@dataclass(frozen=True, slots=True, init=False)
class WizardStep[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """One keyed form or plain-content step."""

    key: str
    label: TextLike
    form: FormSpec[Any] | None
    content: tuple[LayoutNode[RenderTargetT, ContextT], ...]

    def __init__(self, key: str, label: TextLike, body: FormLike[Any] | ContentLike[RenderTargetT, ContextT]) -> None:
        label = Text(label)
        require_key(key, name="WizardStep.key")
        if isinstance(body, Form):
            form_spec: FormSpec[Any] | None = body.spec()
            content: tuple[LayoutNode[RenderTargetT, ContextT], ...] = ()
        elif isinstance(body, FormSpec):
            form_spec = body
            content = ()
        else:
            form_spec = None
            content = normalize_content(body, name=f"WizardStep {key!r}.content")
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "form", form_spec)
        object.__setattr__(self, "content", content)


type WizardAnswers = Mapping[str, FormValues]
type StepSource[RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = (
    Iterable[WizardStep[RenderTargetT, ContextT]]
    | Callable[[WizardAnswers], Iterable[WizardStep[RenderTargetT, ContextT]]]
)
type WizardFinishHandler[ContextT = object] = Callable[
    [TransitionEvent[WizardState, ContextT], WizardAnswers], Awaitable[None]
]


class Wizard[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """A branching wizard that recomputes its step list from retained answers.

    Supply a fixed step sequence or a function that chooses steps from previous answers.
    For example, an account-type answer can reveal business details only for business
    accounts. Hidden answers remain available if the reader switches back; ``live_answers``
    and the finish callback expose only the current branch.

    ``review=True`` adds a final overview with controls to revisit answers. A fixed sequence
    is captured once. Submissions must already be parsed and validated by the form pipeline.

    Use ``layout`` to arrange the current step and its controls alongside host actions.
    """

    def __init__(
        self,
        title: TextLike,
        steps: StepSource[RenderTargetT, ContextT],
        *,
        key: str = "wizard",
        review: WizardReview[RenderTargetT, ContextT] | bool = False,
        layout: Callable[[WizardControls[RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]]
        | None = None,
    ) -> None:
        title = Text(title)
        self.key = require_key(key, name="Wizard.key")
        self.layout = layout
        self.title = title
        self.steps = steps if callable(steps) else tuple(steps)
        self.review: WizardReview[RenderTargetT, ContextT] | None = (
            WizardReview() if review is True else (review or None)
        )
        initial_steps = self._steps(())
        self._initial_state = WizardState(initial_steps[0].key)

    @property
    def initial_state(self) -> WizardState:
        """Return state positioned at the first initial step."""
        return self._initial_state

    @staticmethod
    def _answer_map(
        answers: tuple[WizardAnswer, ...], steps: Sequence[WizardStep[RenderTargetT, ContextT]] | None = None
    ) -> WizardAnswers:
        """Expand retained answers, optionally limiting them to the live branch."""
        retained = {answer.step: dict(answer.values) for answer in answers}
        if steps is not None:
            retained = {step.key: retained[step.key] for step in steps if step.key in retained}
        return MappingProxyType(retained)

    def _steps(self, answers: tuple[WizardAnswer, ...]) -> tuple[WizardStep[RenderTargetT, ContextT], ...]:
        """Resolve and validate the branch selected by retained answers."""
        resolved = tuple(self.steps(self._answer_map(answers)) if callable(self.steps) else self.steps)
        if any(not isinstance(step, WizardStep) for step in resolved):
            message = "Wizard steps must contain WizardStep instances"
            raise TypeError(message)
        if not resolved:
            message = "Wizard's computed branch must contain at least one step"
            raise ValueError(message)
        keys = [step.key for step in resolved]
        if len(set(keys)) != len(keys):
            message = f"Wizard step keys must be unique: {keys!r}"
            raise ValueError(message)
        if REVIEW_STEP in keys:
            message = f"Wizard step key {REVIEW_STEP!r} is reserved for the review screen"
            raise ValueError(message)
        if "back" in keys:
            message = "Wizard step key 'back' is reserved for the Back button"
            raise ValueError(message)
        return resolved

    def live_steps(self, state: WizardState) -> tuple[WizardStep[RenderTargetT, ContextT], ...]:
        """Return the branch visible for all answers currently retained."""
        return self._steps(state.answers)

    def live_answers(self, state: WizardState) -> WizardAnswers:
        """Return only answers belonging to the current computed branch."""
        return self._answer_map(state.answers, self.live_steps(state))

    def answered(self, state: WizardState) -> bool:
        """Return whether every current form step has a retained submission."""
        return self._unanswered(self.live_steps(state), state.answers) is None

    @staticmethod
    def _unanswered(
        steps: Sequence[WizardStep[RenderTargetT, ContextT]], answers: tuple[WizardAnswer, ...]
    ) -> str | None:
        retained = {answer.step for answer in answers}
        return next((step.key for step in steps if step.form is not None and step.key not in retained), None)

    def restore_answers(self, state: WizardState, answers: tuple[WizardAnswer, ...]) -> WizardState:
        """Restore all branches and keep the open step while it is still usable.

        When the step disappears or Review loses an answer, resume at the first
        unanswered form. Restoring a draft always reopens a completed wizard.
        """
        live = self._steps(answers)
        missing = self._unanswered(live, answers)
        on_review = self.review is not None and state.current == REVIEW_STEP
        if (not on_review and all(step.key != state.current for step in live)) or (
            missing is not None and (on_review or state.reviewing)
        ):
            return WizardState(missing or live[0].key, answers)
        return replace(state, answers=answers, complete=False)

    @staticmethod
    def _store(answers: tuple[WizardAnswer, ...], step: str, submitted: FormValues) -> tuple[WizardAnswer, ...]:
        """Replace one retained answer while preserving other branches."""
        replacement = WizardAnswer(step, tuple(submitted.items()))
        for index, answer in enumerate(answers):
            if answer.step == step:
                return (*answers[:index], replacement, *answers[index + 1 :])
        return (*answers, replacement)

    @staticmethod
    def _index(steps: tuple[WizardStep[RenderTargetT, ContextT], ...], key: str) -> int:
        """Locate a step, falling back to the first live step."""
        return next((index for index, step in enumerate(steps) if step.key == key), 0)

    def transition(
        self,
        state: WizardState,
        action: str,
        *,
        values: tuple[str, ...] = (),
        submitted: FormValues | None = None,
    ) -> WizardState:
        """Navigate, submit, review, or finish the current branch."""
        del values
        live = self.live_steps(state)
        at_review = state.current == REVIEW_STEP
        # An edit opened from review returns there instead of advancing to the next step.
        returns_to_review = self.review is not None and state.reviewing
        if self.review is not None and (action == "review" or (returns_to_review and action in {"back", "next"})):
            missing = self._unanswered(live, state.answers)
            if missing is None:
                return replace(state, current=REVIEW_STEP, reviewing=True, complete=False)
            if action != "back" or missing != state.current:
                return WizardState(missing, state.answers, reviewing=True)
            # Review stays closed until this form is answered. Go back to the previous
            # step, where the reader can undo the choice that made it required.
            state = replace(state, reviewing=False)
        if self.review is not None and action.startswith("goto:"):
            step_key = action.removeprefix("goto:")
            if step_key not in {step.key for step in live}:
                return state
            return replace(state, current=step_key, reviewing=True, complete=False)
        index = self._index(live, state.current)
        if action == "back":
            if at_review:
                return state
            return replace(state, current=live[max(0, index - 1)].key, complete=False)
        if action == "next":
            return replace(state, current=live[min(len(live) - 1, index + 1)].key, complete=False)
        if action == "finish":
            if self._unanswered(live, state.answers) is not None:
                return state
            return replace(state, complete=True)
        if not action.startswith("submit:") or submitted is None:
            return state

        step_key = action.removeprefix("submit:")
        if step_key not in {step.key for step in live}:
            return state
        submitted_index = self._index(live, step_key)
        answers = self._store(state.answers, step_key, submitted)
        recomputed = self._steps(answers)
        # A step can disappear once answered. Its replacement still needs a turn.
        next_index = next(
            (position + 1 for position, step in enumerate(recomputed) if step.key == step_key),
            submitted_index,
        )
        if returns_to_review or next_index >= len(recomputed):
            # Editing a previous answer may have made another form required.
            if missing := self._unanswered(recomputed, answers):
                return WizardState(missing, answers, reviewing=returns_to_review)
            if self.review is not None:
                return WizardState(REVIEW_STEP, answers, reviewing=True)
            return WizardState(recomputed[-1].key, answers, complete=True)
        return WizardState(recomputed[next_index].key, answers)

    def _prefilled(self, step: WizardStep[RenderTargetT, ContextT], state: WizardState) -> FormSpec[Any]:
        """Apply a retained answer to one form step."""
        assert step.form is not None
        attempted = self._answer_map(state.answers).get(step.key)
        return step.form if attempted is None else step.form.with_prefill(attempted)

    def form_for(self, state: WizardState, action: str) -> FormSpec[Any] | None:
        """Resolve a routed form action to the schema its handler should present."""
        if not action.startswith("submit:"):
            return None
        key = action.removeprefix("submit:")
        step = next((candidate for candidate in self.live_steps(state) if candidate.key == key), None)
        return None if step is None or step.form is None else self._prefilled(step, state)

    def render(
        self, state: WizardState, controls: MachineControls[RenderTargetT, ContextT]
    ) -> DocumentLike[RenderTargetT, ContextT]:
        steps = self.live_steps(state)
        answers = self._answer_map(state.answers, steps)
        index = None if self.review is not None and state.current == REVIEW_STEP else self._index(steps, state.current)
        view = WizardControls(self, state, steps, index, answers, controls)
        return self.layout(view) if self.layout is not None else view.render()


@dataclass(frozen=True, slots=True)
class WizardControls[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """The live branch and controls for one step. On Review, current and index are None."""

    machine: Wizard[RenderTargetT, ContextT]
    state: WizardState
    steps: tuple[WizardStep[RenderTargetT, ContextT], ...]
    index: int | None
    answers: WizardAnswers
    _driver: MachineControls[RenderTargetT, ContextT]

    @property
    def current(self) -> WizardStep[RenderTargetT, ContextT] | None:
        return None if self.index is None else self.steps[self.index]

    @property
    def answered(self) -> bool:
        return self.machine._unanswered(self.steps, self.state.answers) is None

    @property
    def _editing(self) -> bool:
        """Whether Review opened this step. A form it still needs is not an edit."""
        current = self.current
        return (
            self.machine.review is not None
            and self.state.reviewing
            and current is not None
            and (current.form is None or current.key in self.answers)
        )

    def goto(self, key: str) -> Action[ContextT]:
        """Edit a live step and return to Review after submission."""
        step = next((step for step in self.steps if step.key == key), None)
        if self.machine.review is None or step is None:
            raise KeyError(key)
        return self._driver.action(step.label, f"goto:{key}", key=f"{self.machine.key}.goto.{key}", navigation=True)

    def finish(self) -> Action[ContextT]:
        """Confirm the draft once every live form has an answer."""
        return self._driver.action(
            self._driver.chrome.finish,
            "finish",
            key=f"{self.machine.key}.finish",
            tone=Tone.SUCCESS,
            available=self.answered,
        )

    def back(self) -> Action[ContextT] | None:
        """Go to the previous step or leave an edit opened from Review."""
        if self.index is None or (self.index == 0 and not self._editing):
            return None
        return self._driver.action(self._driver.chrome.back, "back", key=f"{self.machine.key}.back", navigation=True)

    def primary(self) -> Action[ContextT] | FormTrigger[ContextT]:
        """Open the relevant prefilled form, advance the wizard or finish Review."""
        if self.index is None:
            return self.finish()
        current = self.steps[self.index]
        following = self.steps[self.index + 1] if self.index + 1 < len(self.steps) else None
        chrome = self._driver.chrome
        editing = self._editing
        last_label = chrome.review if self.machine.review is not None else chrome.finish
        if current.form is not None:
            step = current
            label = chrome.edit if editing else last_label if following is None else chrome.continue_step
        elif following is not None and following.form is not None and not editing:
            step = following
            label = chrome.next
        else:
            if editing or (following is None and self.machine.review is not None):
                return self._driver.action(chrome.review, "review", key=f"{self.machine.key}.primary")
            if following is None:
                return self.finish()
            return self._driver.action(chrome.next, "next", key=f"{self.machine.key}.primary")
        return self._driver.form(
            self.machine._prefilled(step, self.state),
            f"submit:{step.key}",
            key=f"{self.machine.key}.{step.key}",
            label=label,
        )

    def render(
        self, *, footer: LayoutNode[RenderTargetT, ContextT] | None = None
    ) -> DocumentLike[RenderTargetT, ContextT]:
        """Render the current step, optionally replacing the last row."""
        if footer is None:
            footer = build_actions(
                self.primary(), self.back(), key=f"{self.machine.key}.chrome", overflow=ControlOverflow.WRAP
            )
        if self.index is None:
            return self._render_review(footer)
        current = self.steps[self.index]
        return stack(
            heading(self.machine.title),
            note(self._driver.chrome.step_progress(self.index + 1, len(self.steps))) if len(self.steps) > 1 else None,
            heading(current.label, level=3),
            *self._driver.content(current.content),
            footer,
        )

    @staticmethod
    def _summarize_step(
        step: WizardStep[RenderTargetT, ContextT], answer: FormValues | None, unanswered: TextLike
    ) -> TextLike:
        """Show the answers using the same labels the reader chose from."""
        if step.form is None or answer is None:
            return unanswered
        shown = [
            text
            for form_field in step.form.items
            if isinstance(form_field, FormField)
            if (text := answer_text(form_field, answer.get(form_field.key))) is not None
        ]
        return Text.join(", ", shown) if shown else unanswered

    def _render_review(self, footer: LayoutNode[RenderTargetT, ContextT]) -> DocumentLike[RenderTargetT, ContextT]:
        review = self.machine.review
        assert review is not None
        steps = tuple(step for step in self.steps if step.form is not None)
        chrome = self._driver.chrome
        body: tuple[LayoutNode[RenderTargetT, ContextT], ...] = ()
        if review.summarize is not None:
            body = self._driver.content(
                normalize_content(review.summarize(self.answers), name=f"Wizard {self.machine.key!r} review")
            )
        elif steps:
            body = (
                fields(
                    *(
                        field(step.label, self._summarize_step(step, self.answers.get(step.key), chrome.unanswered))
                        for step in steps
                    )
                ),
            )
        return stack(
            heading(self.machine.title),
            heading(review.label if review.label is not None else chrome.review, level=3),
            *body,
            build_actions(
                *(self.goto(step.key) for step in steps),
                key=f"{self.machine.key}.review",
                overflow="menu",
            )
            if steps
            else None,
            note(review.note) if review.note is not None else None,
            footer,
        )
