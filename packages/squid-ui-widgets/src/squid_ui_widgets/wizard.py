"""A mounted branching wizard with typed answers and completion callbacks."""

from collections.abc import Callable
from typing import override

from squid_ui.authoring.semantic import DocumentLike
from squid_ui.content.text import Text, TextLike
from squid_ui.target_types import RenderTarget
from squid_ui_widgets.drivers import ComponentDriver, TransitionEvent
from squid_ui_widgets.machines.wizard import REVIEW_STEP as REVIEW_STEP
from squid_ui_widgets.machines.wizard import StepSource as StepSource
from squid_ui_widgets.machines.wizard import Wizard as WizardMachine
from squid_ui_widgets.machines.wizard import WizardAnswer as WizardAnswer
from squid_ui_widgets.machines.wizard import WizardAnswers as WizardAnswers
from squid_ui_widgets.machines.wizard import WizardControls as WizardControls
from squid_ui_widgets.machines.wizard import WizardFinishHandler as WizardFinishHandler
from squid_ui_widgets.machines.wizard import WizardReview as WizardReview
from squid_ui_widgets.machines.wizard import WizardState as WizardState
from squid_ui_widgets.machines.wizard import WizardStep as WizardStep


class Wizard[RenderTargetT: RenderTarget = RenderTarget, ContextT = object](
    ComponentDriver[WizardState, RenderTargetT, ContextT]
):
    """Own a wizard's state and notify when it completes or its final answers change.

    The callback receives only answers in the current branch. It may run again after
    the reader corrects an answer, and must request finish_on_success if completion
    should close the presentation. Machine state is not persisted automatically.
    """

    @property
    @override
    def machine(self) -> WizardMachine[RenderTargetT, ContextT]:
        """The pure definition used by this component."""
        return self._definition

    def __init__(
        self,
        title: TextLike,
        steps: StepSource[RenderTargetT, ContextT],
        *,
        key: str = "wizard",
        review: WizardReview[RenderTargetT, ContextT] | bool = False,
        layout: Callable[[WizardControls[RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]]
        | None = None,
        initial_state: WizardState | None = None,
        on_finish: WizardFinishHandler[ContextT] | None = None,
    ) -> None:
        title = Text(title)
        machine = WizardMachine[RenderTargetT, ContextT](title, steps, key=key, review=review, layout=layout)

        async def changed(event: TransitionEvent[WizardState, ContextT]) -> None:
            state, previous = event.state, event.previous
            # The last form stays open after finishing, so its answers can be corrected and sent again.
            if (
                on_finish is not None
                and state.complete
                and (not previous.complete or state.answers != previous.answers)
            ):
                await on_finish(event, machine.live_answers(event.state))

        self._definition = machine
        super().__init__(
            machine,
            initial=machine.initial_state if initial_state is None else initial_state,
            on_change=changed,
        )
