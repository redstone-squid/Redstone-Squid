"""Choose one terminal option, with a helper for Confirm/Cancel prompts."""

from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import override

from squid_ui.authoring.semantic import Action, ControlOverflow, DocumentLike, Emphasis, LayoutNode, RoutedAction, Tone
from squid_ui.content.text import Text, TextLike
from squid_ui.factories import actions as build_actions
from squid_ui.factories import stack, status
from squid_ui.palette import Role
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._content import ContentLike, normalize_content, require_key
from squid_ui_widgets.drivers import ComponentDriver, FormValues, MachineControls, TransitionEvent


@dataclass(frozen=True, slots=True)
class DecisionOption:
    """One terminal choice and its display policy."""

    key: str
    label: TextLike
    tone: Tone | Role = Tone.NEUTRAL
    emphasis: Emphasis = Emphasis.NORMAL


@dataclass(frozen=True, slots=True)
class DecisionState:
    """The chosen option key, or `None` before a decision."""

    decided: str | None = None


type DecisionHandler[ContextT = object] = Callable[[TransitionEvent[DecisionState, ContextT], str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class DecisionControls[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """A prompt, its localized options and the verdict for this render."""

    key: str
    prompt: tuple[LayoutNode[RenderTargetT, ContextT], ...]
    options: Mapping[str, DecisionOption]
    selected: DecisionOption | None
    _driver: MachineControls[RenderTargetT, ContextT]

    def choose(self, key: str) -> Action[ContextT] | RoutedAction:
        """Build one option through this decision's mounted or routed driver."""
        option = self.options[key]
        return self._driver.action(
            option.label,
            f"choose:{key}",
            key=f"{self.key}.{key}",
            tone=option.tone,
            emphasis=option.emphasis,
            available=self.selected is None,
        )


type DecisionLayout[RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = Callable[
    [DecisionControls[RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]
]


class Decision[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """A pending prompt that becomes immutable after one valid choice."""

    def __init__(
        self,
        prompt: ContentLike[RenderTargetT, ContextT],
        options: Iterable[DecisionOption],
        *,
        key: str = "decision",
        layout: DecisionLayout[RenderTargetT, ContextT] | None = None,
    ) -> None:
        self.key = require_key(key, name="Decision.key")
        self.prompt = normalize_content(prompt, name="Decision.prompt")
        self.options = tuple(options)
        self.layout = layout
        keys = [option.key for option in self.options]
        if not self.options:
            message = "Decision needs at least one option"
            raise ValueError(message)
        if any(not key for key in keys) or len(set(keys)) != len(keys):
            message = f"Decision option keys must be non-empty and unique: {keys!r}"
            raise ValueError(message)

    @property
    def initial_state(self) -> DecisionState:
        """Return an undecided state."""
        return DecisionState()

    def build_component(
        self,
        *,
        on_decide: DecisionHandler[ContextT] | None = None,
        finish_on: Collection[str] = (),
    ) -> ComponentDriver[DecisionState, RenderTargetT, ContextT]:
        """Build a component shell and dispatch the chosen option.

        The shell stays open unless finish_on includes the option key or its choose:key
        action. A configured finish runs after the callback succeeds.
        """
        finish = frozenset(finish_on)

        async def changed(event: TransitionEvent[DecisionState, ContextT]) -> None:
            # Drivers also deliver no-op events. A late press cannot change the
            # verdict, repeat its effects, or close the presentation.
            chosen = event.state.decided
            if event.previous.decided is not None or chosen is None:
                await event.source.acknowledge()
                return
            if on_decide is not None:
                await on_decide(event, chosen)
            if chosen in finish or event.action in finish:
                event.source.finish_on_success()

        return ComponentDriver(self, on_change=changed)

    def transition(
        self,
        state: DecisionState,
        action: str,
        *,
        values: tuple[str, ...] = (),
        submitted: FormValues | None = None,
    ) -> DecisionState:
        """Accept the first valid choice and ignore later actions."""
        del values, submitted
        if state.decided is not None or not action.startswith("choose:"):
            return state
        key = action.removeprefix("choose:")
        return DecisionState(key) if key in {option.key for option in self.options} else state

    def controls(
        self, state: DecisionState, controls: MachineControls[RenderTargetT, ContextT]
    ) -> DecisionControls[RenderTargetT, ContextT]:
        """Bind the current verdict and options to the supplied driver."""
        options = MappingProxyType({option.key: option for option in self._options(controls)})
        selected = options.get(state.decided) if state.decided is not None else None
        if state.decided is not None and selected is None:
            message = f"Unknown decision option {state.decided!r}"
            raise ValueError(message)
        return DecisionControls(self.key, controls.content(self.prompt), options, selected, controls)

    def render(
        self, state: DecisionState, controls: MachineControls[RenderTargetT, ContextT]
    ) -> DocumentLike[RenderTargetT, ContextT]:
        """Replace the options with the verdict unless a custom layout handles it."""
        decision = self.controls(state, controls)
        if self.layout is not None:
            return self.layout(decision)
        if (selected := decision.selected) is not None:
            return stack(
                *decision.prompt,
                status(controls.chrome.decided(selected.label), tone=selected.tone),
            )
        return stack(
            *decision.prompt,
            build_actions(
                *(decision.choose(key) for key in decision.options),
                key=f"{self.key}.options",
                overflow=ControlOverflow.WRAP,
            ),
        )

    def _options(self, controls: MachineControls[RenderTargetT, ContextT]) -> tuple[DecisionOption, ...]:
        """Return the options to render, allowing specializations to localize labels."""
        del controls
        return self.options


class _Confirmation[RenderTargetT: RenderTarget = RenderTarget, ContextT = object](Decision[RenderTargetT, ContextT]):
    """Two-option confirmation specialization."""

    def __init__(
        self,
        prompt: ContentLike[RenderTargetT, ContextT],
        *,
        key: str,
        confirm_label: TextLike | None,
        cancel_label: TextLike | None,
        tone: Tone | Role,
        layout: DecisionLayout[RenderTargetT, ContextT] | None,
    ) -> None:
        confirm_label = None if confirm_label is None else Text(confirm_label)
        cancel_label = None if cancel_label is None else Text(cancel_label)
        super().__init__(
            prompt,
            (
                DecisionOption("confirm", confirm_label or "Confirm", tone, Emphasis.STRONG),
                DecisionOption("cancel", cancel_label or "Cancel"),
            ),
            key=key,
            layout=layout,
        )
        self.confirm_label = confirm_label
        self.cancel_label = cancel_label

    @override
    def _options(self, controls: MachineControls[RenderTargetT, ContextT]) -> tuple[DecisionOption, ...]:
        """Resolve default confirmation labels from the current chrome."""
        return (
            DecisionOption(
                "confirm",
                self.confirm_label or controls.chrome.confirm,
                self.options[0].tone,
                self.options[0].emphasis,
            ),
            DecisionOption("cancel", self.cancel_label or controls.chrome.cancel),
        )


def confirm[RenderTargetT: RenderTarget, ContextT = object](
    prompt: ContentLike[RenderTargetT, ContextT],
    *,
    key: str = "confirm",
    on_confirm: Callable[[TransitionEvent[DecisionState, ContextT]], Awaitable[None]],
    on_cancel: Callable[[TransitionEvent[DecisionState, ContextT]], Awaitable[None]] | None = None,
    confirm_label: TextLike | None = None,
    cancel_label: TextLike | None = None,
    tone: Tone | Role = Tone.DANGER,
    layout: DecisionLayout[RenderTargetT, ContextT] | None = None,
) -> ComponentDriver[DecisionState, RenderTargetT, ContextT]:
    """Build a two-option decision shell with confirm and cancel callbacks.

    Choosing replaces both options with the verdict. Callbacks may request finish_on_success to close
    the presentation; the shell does not close automatically.
    """
    machine = _Confirmation(
        prompt,
        key=key,
        confirm_label=confirm_label,
        cancel_label=cancel_label,
        tone=tone,
        layout=layout,
    )

    async def decided(event: TransitionEvent[DecisionState, ContextT], chosen: str) -> None:
        if chosen == "confirm":
            await on_confirm(event)
        elif on_cancel is not None:
            await on_cancel(event)

    return machine.build_component(on_decide=decided)
