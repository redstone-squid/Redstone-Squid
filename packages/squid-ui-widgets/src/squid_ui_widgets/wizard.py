"""A mounted branching wizard with typed answers and completion callbacks."""

from collections.abc import Callable
from dataclasses import KW_ONLY
from typing import override

from squid_reactivity import computed
from squid_ui.authoring.semantic import DocumentLike
from squid_ui.content.text import TextLike
from squid_ui.target_types import RenderTarget
from squid_ui_widgets.drivers import MachineComponent, TransitionEvent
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
    MachineComponent[WizardState, RenderTargetT, ContextT]
):
    """Own a wizard's state and notify when it completes or its final answers change.

    The callback receives only answers in the current branch. It may run again after
    the reader corrects an answer, and must request finish_on_success if completion
    should close the presentation. Machine state is not persisted automatically.
    """

    title: TextLike
    steps: StepSource[RenderTargetT, ContextT]
    _: KW_ONLY
    key: str = "wizard"
    review: WizardReview[RenderTargetT, ContextT] | bool = False
    layout: Callable[[WizardControls[RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]] | None = None
    initial_state: WizardState | None = None
    on_finish: WizardFinishHandler[ContextT] | None = None

    @property
    @override
    def machine(self) -> WizardMachine[RenderTargetT, ContextT]:
        """The pure definition used by this component."""
        return self._definition

    @computed
    def _definition(self) -> WizardMachine[RenderTargetT, ContextT]:
        return WizardMachine[RenderTargetT, ContextT](
            self.title, self.steps, key=self.key, review=self.review, layout=self.layout
        )

    @override
    async def _transitioned(self, event: TransitionEvent[WizardState, ContextT]) -> None:
        state, previous = event.state, event.previous
        # The last form stays open after finishing, so its answers can be corrected and sent again.
        if (
            self.on_finish is not None
            and state.complete
            and (not previous.complete or state.answers != previous.answers)
        ):
            await self.on_finish(event, self.machine.live_answers(state))

    @override
    def setup(self) -> None:
        initial = self.machine.initial_state
        self.machine_state = initial if self.initial_state is None else self.initial_state
