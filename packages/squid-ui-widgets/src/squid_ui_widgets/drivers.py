"""Connect pure widget transitions to local callbacks or routed control IDs.

A machine describes what to show for a state and what state follows an action. Its driver
supplies the controls that carry actions back: ComponentDriver stores reactive state and
binds callbacks, while RouteDriver asks the host to encode state into each routed control.
For example, the same Tabs machine can switch a live component's selection or describe a
new selected state for a persistent message's route handler.
"""

from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol, overload, override, runtime_checkable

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
    ListItem,
    RoutedAction,
    RoutedChoices,
    Tone,
)
from squid_ui.chrome import CHROME_CONTEXT, DEFAULT_CHROME, Chrome
from squid_ui.content.text import TextLike
from squid_ui.factories import (
    action,
    choice,
    choices,
    form_trigger,
    routed_action,
    routed_choices,
)
from squid_ui.interactions import ActionEventView, ChoiceEvent, SubmitEvent
from squid_ui.interactions.forms import Form, FormLike, FormSpec
from squid_ui.interactions.ownership import Controlled
from squid_ui.pages import PageEvent, RoutedPage
from squid_ui.palette import Role
from squid_ui.runtime.definition import Component
from squid_ui.target_types import RenderTarget

type FormValues = Mapping[str, object]
"""Values submitted by a heterogeneous form schema."""


@dataclass(frozen=True, slots=True)
class TransitionRoute[StateT]:
    """One routed interaction and the state its custom id must carry.

    ``phase="next"`` means a button's deterministic transition has already been
    applied. ``phase="input"`` means the select or form values arrive with the
    interaction, so the id necessarily carries the state they apply to.
    """

    action: str
    state: StateT
    phase: Literal["next", "input"]


@dataclass(frozen=True, slots=True)
class TransitionEvent[StateT]:
    """A shell interaction after the machine transition has been applied."""

    source: ActionEventView
    action: str
    previous: StateT
    state: StateT
    values: tuple[str, ...] = ()
    submitted: FormValues | None = None


type TransitionHandler[StateT] = Callable[[TransitionEvent[StateT]], Awaitable[None]]
type RouteEncoder[StateT] = Callable[[TransitionRoute[StateT]], str]


class _MissingInitialState:
    """Sentinel distinguishing omission from an explicit state value."""


_MISSING_INITIAL_STATE = _MissingInitialState()


class StateMachine[StateT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object](Protocol):
    """A pure state machine that describes a tree through injected controls.

    Transitions must be deterministic and free of side effects: RouteDriver computes
    button transitions while rendering. Submitted form values must already be parsed
    and validated by the host's form pipeline.
    """

    @property
    def key(self) -> str:
        """Prefix of this machine's control keys. An editor swaps it for its own when nesting the machine."""
        ...

    @property
    def initial_state(self) -> StateT: ...

    def render(
        self, state: StateT, controls: MachineControls[StateT, RenderTargetT, ContextT]
    ) -> DocumentLike[RenderTargetT, ContextT]: ...

    def transition(
        self,
        state: StateT,
        action: str,
        *,
        values: tuple[str, ...] = (),
        submitted: FormValues | None = None,
    ) -> StateT: ...


@runtime_checkable
class FormPresentingMachine[StateT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object](
    StateMachine[StateT, RenderTargetT, ContextT], Protocol
):
    """A machine that can answer one of its own actions with a form.

    Not every machine has forms, so this is a separate shape rather than an optional method
    on `StateMachine`. `Editor` resolves nested sections through it.
    """

    def form_for(self, state: StateT, action: str) -> FormSpec[Any] | None: ...


class MachineControls[StateT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object](Protocol):
    """Control and content construction injected into a pure machine render.

    A mounted form is a layout-level FormTrigger; a routed form is a control that
    must be placed inside an action-controls container.
    """

    @property
    def chrome(self) -> Chrome: ...

    def content(
        self, content: Sequence[LayoutNode[RenderTargetT, ContextT]]
    ) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]: ...

    def action(
        self,
        label: TextLike,
        action_name: str,
        *,
        key: str,
        tone: Tone | Role = Tone.NEUTRAL,
        emphasis: Emphasis = Emphasis.NORMAL,
        available: bool = True,
    ) -> Action[ContextT] | RoutedAction: ...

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
    ) -> Choices | RoutedChoices: ...

    def form(
        self,
        spec: FormLike[Any],
        action_name: str,
        *,
        key: str,
        label: TextLike,
        tone: Tone | Role = Tone.NEUTRAL,
        emphasis: Emphasis = Emphasis.NORMAL,
    ) -> FormTrigger[ContextT] | RoutedAction: ...

    def paged_lines(
        self, lines: Sequence[TextLike], action_name: str, *, key: str, page: int, per: int
    ) -> tuple[LayoutNode[RenderTarget, ContextT], ...]:
        """Show ``lines`` ``per`` at a time, starting at the zero-based ``page`` from machine state.

        A page turn dispatches ``action_name`` with the target page as its only value, so
        the transition should store ``int(values[0])``. The mounted driver hands paging to
        the planner, which draws the host's navigation and may split a page further when it
        does not fit the message. The routed driver uses the same planner boundaries,
        with route IDs instead of callbacks. Route encoders must be safe to call repeatedly
        while planning candidates that may be discarded.
        """
        ...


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
        on_change: TransitionHandler[StateT] | None = None,
        handlers: Mapping[str, TransitionHandler[StateT]] | None = None,
        finish_actions: Collection[str] = (),
    ) -> None: ...

    @overload
    def __init__(
        self,
        machine: StateMachine[StateT, RenderTargetT, ContextT],
        *,
        initial: StateT,
        on_change: TransitionHandler[StateT] | None = None,
        handlers: Mapping[str, TransitionHandler[StateT]] | None = None,
        finish_actions: Collection[str] = (),
    ) -> None: ...

    def __init__(
        self,
        machine: StateMachine[StateT, RenderTargetT, ContextT],
        *,
        initial: StateT | _MissingInitialState = _MISSING_INITIAL_STATE,
        on_change: TransitionHandler[StateT] | None = None,
        handlers: Mapping[str, TransitionHandler[StateT]] | None = None,
        finish_actions: Collection[str] = (),
    ) -> None:
        self._machine = machine
        self.machine_state = machine.initial_state if isinstance(initial, _MissingInitialState) else initial
        self.on_change = on_change
        self.handlers = dict(handlers or {})
        self.finish_actions = frozenset(finish_actions)

    @property
    def machine(self) -> StateMachine[StateT, RenderTargetT, ContextT]:
        """The definition paired with this driver's state for its lifetime."""
        return self._machine

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        """Render the current machine state with mounted controls."""
        chrome = self.inject(CHROME_CONTEXT, DEFAULT_CHROME)
        # `MachineControls` never mentions `StateT` in a member, so BasedPyright cannot solve it
        # while matching a control object structurally and leaves it unbound. Pyrefly solves it.
        controls = _ComponentControls(self, chrome)
        return self.machine.render(self.machine_state, controls)  # pyright: ignore[reportArgumentType]

    async def _dispatch(
        self,
        event: ActionEventView,
        action_name: str,
        *,
        values: tuple[str, ...] = (),
        submitted: FormValues | None = None,
    ) -> None:
        """Apply an interaction, notify handlers, and finish if configured."""
        previous = self.machine_state
        current = self.machine.transition(previous, action_name, values=values, submitted=submitted)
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
    ) -> Action[ContextT]:
        """Bind a mounted action control to machine dispatch."""

        async def trigger(event: ActionEventView) -> None:
            await self.owner._dispatch(event, action_name)

        return action(label, trigger, key=key, tone=tone, emphasis=emphasis, available=available)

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
    ) -> Choices:
        """Bind mounted choices to machine dispatch."""
        del placeholder

        async def choose(event: ChoiceEvent) -> None:
            await self.owner._dispatch(event, action_name, values=event.selected)

        visible = tuple(
            entry if available else choice(entry.label, key=entry.key, available=False) for entry in entries
        )
        return choices(
            *visible,
            key=key,
            selection=selected,
            on_change=choose,
            minimum=minimum,
            maximum=maximum,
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

        async def submitted(event: SubmitEvent) -> None:
            await self.owner._dispatch(event, action_name, submitted=event.values)

        return form_trigger(label, resolved, key=key, on_submit=submitted, tone=tone, emphasis=emphasis)

    def paged_lines(
        self, lines: Sequence[TextLike], action_name: str, *, key: str, page: int, per: int
    ) -> tuple[LayoutNode[RenderTarget, ContextT], ...]:
        """Page the lines with a planner pager whose page the machine state controls."""

        async def turn(event: PageEvent) -> None:
            await self.owner._dispatch(event, action_name, values=(str(event.page),))

        return (
            List(
                tuple(ListItem(str(index), line) for index, line in enumerate(lines)),
                key,
                page_size=per,
                page=Controlled(page, turn),
                markers=False,
            ),
        )


@dataclass(frozen=True, slots=True)
class RouteDriver[StateT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """Inject routed controls into a stateless machine render.

    The host encodes and decodes TransitionRoute.state. A next-phase route already
    contains the button's resulting state; only input-phase routes need transition
    with the submitted selection or form values. For forms, the host obtains the
    schema from form_for and parses the submission before transitioning.

    The host owns authorization, persistence, business callbacks, and replacement
    of the message with a fresh render. Mounted child components cannot be routed.
    """

    route: RouteEncoder[StateT]
    chrome: Chrome = DEFAULT_CHROME
    jump_route: Callable[[TransitionRoute[StateT], int, int], str] | None = None
    """Encode a page-form button from its input transition, current page, and page count.

    The host presents ``page_jump_form(page, pages)``, validates against current
    data, and transitions with ``values=(str(submitted_page - 1),)``. Encoding
    must be deterministic and safe to repeat during planning.
    """

    def render(
        self, machine: StateMachine[StateT, RenderTargetT, ContextT], state: StateT
    ) -> DocumentLike[RenderTargetT, ContextT]:
        """Render `state` with route-backed controls."""
        # As in `ComponentDriver.render`: `MachineControls`'s unused `StateT` is unsolvable for
        # BasedPyright when it matches a control object structurally.
        controls = _RoutedControls(machine, state, self.route, self.chrome, self.jump_route)
        return machine.render(state, controls)  # pyright: ignore[reportArgumentType]

    def transition(
        self,
        machine: StateMachine[StateT, RenderTargetT, ContextT],
        state: StateT,
        action_name: str,
        *,
        values: tuple[str, ...] = (),
        submitted: FormValues | None = None,
    ) -> StateT:
        """Apply input received by a routed select or form handler."""
        return machine.transition(state, action_name, values=values, submitted=submitted)


class _RoutedControls[StateT, RenderTargetT: RenderTarget, ContextT = object]:
    """Route-backed control bindings for one stateless render."""

    def __init__(
        self,
        machine: StateMachine[StateT, RenderTargetT, ContextT],
        current: StateT,
        route: RouteEncoder[StateT],
        chrome: Chrome,
        jump_route: Callable[[TransitionRoute[StateT], int, int], str] | None,
    ) -> None:
        self.machine = machine
        self.current = current
        self.route = route
        self.chrome = chrome
        self.jump_route = jump_route

    def content(
        self, content: Sequence[LayoutNode[RenderTargetT, ContextT]]
    ) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        """Return portable content and reject mounted child components."""
        nodes: list[LayoutNode[RenderTargetT, ContextT]] = []
        for item in content:
            if isinstance(item, Component):
                message = (
                    f"a routed machine cannot embed {type(item).__name__}; "
                    "render frontend-neutral content from route state instead"
                )
                raise TypeError(message)
            nodes.append(item)
        return tuple(nodes)

    def action(
        self,
        label: TextLike,
        action_name: str,
        *,
        key: str,
        tone: Tone | Role = Tone.NEUTRAL,
        emphasis: Emphasis = Emphasis.NORMAL,
        available: bool = True,
    ) -> RoutedAction:
        """Encode the deterministic next state into a routed control."""
        next_state = self.machine.transition(self.current, action_name)
        route_id = self.route(TransitionRoute(action_name, next_state, "next"))
        return routed_action(label, route_id, key=key, tone=tone, emphasis=emphasis, available=available)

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
    ) -> RoutedChoices:
        """Encode an input-phase route for a choice control."""
        route_id = self.route(TransitionRoute(action_name, self.current, "input"))
        return routed_choices(
            *entries,
            route_id=route_id,
            key=key,
            selected=selected,
            placeholder=placeholder,
            minimum=minimum,
            maximum=maximum,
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
    ) -> RoutedAction:
        """Encode an input-phase route for a form trigger."""
        del spec
        route_id = self.route(TransitionRoute(action_name, self.current, "input"))
        return routed_action(label, route_id, key=key, tone=tone, emphasis=emphasis)

    def paged_lines(
        self, lines: Sequence[TextLike], action_name: str, *, key: str, page: int, per: int
    ) -> tuple[LayoutNode[RenderTarget, ContextT], ...]:
        """Let the planner resolve page boundaries and encode persistent navigation."""

        def turn(target: int) -> str:
            next_state = self.machine.transition(self.current, action_name, values=(str(target),))
            return self.route(TransitionRoute(action_name, next_state, "next"))

        def seek() -> str:
            return self.route(TransitionRoute(action_name, self.current, "input"))

        jump_route = self.jump_route

        def jump(current_page: int, pages: int) -> str:
            assert jump_route is not None
            return jump_route(TransitionRoute(action_name, self.current, "input"), current_page, pages)

        owner = RoutedPage(page, turn, seek, jump if jump_route is not None else None)
        return (
            List(
                tuple(ListItem(str(index), line) for index, line in enumerate(lines)),
                key,
                page_size=per,
                page=owner,
                markers=False,
            ),
        )
