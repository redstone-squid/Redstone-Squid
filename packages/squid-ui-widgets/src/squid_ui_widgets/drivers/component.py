"""Mount a state machine and bind controls to its reactive state."""

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace
from typing import Any, overload, override

import squid_ui as ui
from squid_reactivity import state
from squid_ui.authoring.semantic import (
    Action,
    Choice,
    Choices,
    DocumentLike,
    Emphasis,
    FormTrigger,
    LayoutNode,
    List,
    Paginated,
    Tone,
)
from squid_ui.chrome import Chrome
from squid_ui.content.text import TextLike
from squid_ui.factories import (
    action,
    choices,
    form_trigger,
)
from squid_ui.interactions import ActionEvent, ChoiceEvent, SubmitEvent
from squid_ui.interactions.commands import CommandPolicy
from squid_ui.interactions.forms import Form, FormLike, FormValidationMode
from squid_ui.interactions.ownership import Controlled
from squid_ui.pages import PageEvent
from squid_ui.palette import Role
from squid_ui.planning.pagination.navigation import NAVIGATION_MODE
from squid_ui.runtime.definition import Component
from squid_ui.runtime.histories import History, HistoryRecorder
from squid_ui.target_types import RenderTarget
from squid_ui_widgets.drivers.contracts import (
    _MISSING_INITIAL_STATE,
    FormValues,
    StateMachine,
    TransitionEvent,
    TransitionHandler,
    _MissingInitialState,
)


class ComponentDriver[StateT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object](
    Component[RenderTargetT, ContextT]
):
    """Keep machine state in memory and bind controls to transition callbacks.

    State is assigned before ``on_change`` and the action-specific handler run, even when
    the transition returns unchanged state. The driver opens no transaction itself; a
    frontend such as MessageRoot can roll back these reactive writes when a callback fails.
    Direct calls outside a transaction leave the assigned state in place.

    Configured finish actions request closure after both callbacks succeed. Application
    callbacks own durable persistence and business actions.
    """

    # RouteDriver is the restart boundary; a generic state dataclass has no honest JSON
    # decoder for durable component restoration.
    machine_state: StateT = state()

    @overload
    def __init__(
        self,
        machine: StateMachine[StateT, RenderTargetT, ContextT],
        *,
        on_change: TransitionHandler[StateT, ContextT] | None = None,
        handlers: Mapping[str, TransitionHandler[StateT, ContextT]] | None = None,
        finish_actions: Collection[str] = (),
    ) -> None: ...

    @overload
    def __init__(
        self,
        machine: StateMachine[StateT, RenderTargetT, ContextT]
        | Callable[[], StateMachine[StateT, RenderTargetT, ContextT]],
        *,
        initial: StateT,
        on_change: TransitionHandler[StateT, ContextT] | None = None,
        handlers: Mapping[str, TransitionHandler[StateT, ContextT]] | None = None,
        finish_actions: Collection[str] = (),
    ) -> None: ...

    def __init__(
        self,
        machine: StateMachine[StateT, RenderTargetT, ContextT]
        | Callable[[], StateMachine[StateT, RenderTargetT, ContextT]],
        *,
        initial: StateT | _MissingInitialState = _MISSING_INITIAL_STATE,
        on_change: TransitionHandler[StateT, ContextT] | None = None,
        handlers: Mapping[str, TransitionHandler[StateT, ContextT]] | None = None,
        finish_actions: Collection[str] = (),
    ) -> None:
        self._machine = machine
        self.machine_state = self.machine.initial_state if isinstance(initial, _MissingInitialState) else initial
        self.on_change = on_change
        self.handlers = dict(handlers or {})
        self.finish_actions = frozenset(finish_actions)
        self._tracking: ui.Recording | None = None

    def track[T](
        self,
        history: History,
        *,
        label: TextLike,
        select: Callable[[StateT], T],
        restore: Callable[[StateT, T], StateT],
        enabled: Callable[[], bool] | None = None,
    ) -> HistoryRecorder:
        """Track selected machine values and return the recorder for edits outside this driver.

        Attach once during setup. Restoration uses the current state and bypasses
        transition handlers, so navigation and saved baselines can stay intact.
        """
        if self._tracking is not None:
            message = "this driver already tracks edits"
            raise ValueError(message)

        def restore_values(values: T) -> None:
            self.machine_state = restore(self.machine_state, values)

        recorder = history.project(read=lambda: select(self.machine_state), restore=restore_values, enabled=enabled)
        self._tracking = ui.Recording(recorder, label)
        return recorder

    @property
    def machine(self) -> StateMachine[StateT, RenderTargetT, ContextT]:
        """The definition paired with this driver's state, rebuilt from reactive state if given a function."""
        return self._machine() if callable(self._machine) else self._machine

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        """Render the current machine state with mounted controls."""
        chrome = ui.use(ui.chrome.current, default=ui.chrome.default)
        controls = _ComponentControls(self, chrome)
        return self.machine.render(self.machine_state, controls)

    async def _dispatch(
        self,
        event: ActionEvent[ContextT],
        action_name: str,
        *,
        values: tuple[str, ...] = (),
        submitted: FormValues | None = None,
    ) -> None:
        """Apply an interaction, notify handlers, and finish if configured."""
        previous = self.machine_state
        current = self.machine.transition(previous, action_name, values=values, submitted=submitted)
        if self._tracking is not None:
            self._tracking.record(event.transaction)
        self.machine_state = current
        transition_event = TransitionEvent(event, action_name, previous, current, values, submitted)
        if self.on_change is not None:
            await self.on_change(transition_event)
        if handler := self.handlers.get(action_name):
            await handler(transition_event)
        if action_name in self.finish_actions:
            event.finish_on_success()


class _ComponentControls[StateT, RenderTargetT: RenderTarget, ContextT = object]:
    """Mounted control bindings for one component driver."""

    def __init__(self, owner: ComponentDriver[StateT, RenderTargetT, ContextT], chrome: Chrome) -> None:
        self.owner = owner
        self.chrome = chrome

    def content(
        self, content: Sequence[LayoutNode[RenderTargetT, ContextT]]
    ) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        """Pass layout children through for normal component expansion."""
        return tuple(content)

    def action(
        self,
        label: TextLike,
        action_name: str,
        *,
        key: str,
        tone: Tone | Role = Tone.NEUTRAL,
        emphasis: Emphasis = Emphasis.NORMAL,
        available: bool = True,
        navigation: bool = False,
    ) -> Action[ContextT]:
        """Bind a mounted action control to machine dispatch."""

        async def trigger(event: ActionEvent[ContextT]) -> None:
            await self.owner._dispatch(event, action_name)

        mode = NAVIGATION_MODE if navigation else None
        return action(label, trigger, key=key, tone=tone, emphasis=emphasis, available=available, mode=mode)

    def choices(
        self,
        entries: Sequence[Choice],
        action_name: str,
        *,
        key: str,
        selected: tuple[str, ...],
        minimum: int,
        maximum: int,
        placeholder: TextLike | None = None,
        available: bool = True,
        navigation: bool = False,
    ) -> Choices[ContextT]:
        """Bind mounted choices to machine dispatch."""

        async def choose(event: ChoiceEvent[ContextT]) -> None:
            await self.owner._dispatch(event, action_name, values=event.selected)

        return choices(
            *entries,
            key=key,
            selection=selected,
            on_change=ui.command(choose, mode=NAVIGATION_MODE) if navigation else choose,
            minimum=minimum,
            maximum=maximum,
            placeholder=placeholder,
            available=available,
        )

    def form(
        self,
        spec: FormLike[Any],
        action_name: str,
        *,
        key: str,
        label: TextLike,
        tone: Tone | Role = Tone.NEUTRAL,
        emphasis: Emphasis = Emphasis.NORMAL,
    ) -> FormTrigger[ContextT]:
        """Bind a mounted form submission to machine dispatch."""
        resolved = spec.spec() if isinstance(spec, Form) else spec
        if resolved.validation is FormValidationMode.ACCEPT_AND_MARK and resolved.on_invalid is None:
            # Transitions receive only parsed values. They cannot distinguish
            # a partial invalid submission from a successful edit.
            resolved = replace(resolved, validation=FormValidationMode.RETRY)

        async def submitted(event: SubmitEvent[ContextT]) -> None:
            await self.owner._dispatch(event, action_name, submitted=event.values)

        return form_trigger(label, resolved, key=key, on_submit=submitted, tone=tone, emphasis=emphasis)

    def paged[NodeT: List | Paginated[Any, Any]](self, node: NodeT, action_name: str, *, page: int) -> NodeT:
        async def turn(event: PageEvent[ContextT]) -> None:
            await self.owner._dispatch(event, action_name, values=(str(event.page),))

        return replace(node, page=Controlled(page, turn, CommandPolicy(NAVIGATION_MODE)))
