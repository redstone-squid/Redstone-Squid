"""State machines and the controls supplied by their drivers."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

from squid_ui.authoring.semantic import (
    Action,
    Choice,
    Choices,
    DocumentLike,
    Emphasis,
    FormTrigger,
    LayoutNode,
    RoutedAction,
    RoutedChoices,
    Tone,
)
from squid_ui.chrome import Chrome
from squid_ui.content.text import TextLike
from squid_ui.interactions import ActionEventView
from squid_ui.interactions.forms import FormLike, FormSpec
from squid_ui.palette import Role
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

    Place the result of form() in an Actions group to support both mounted forms
    and route-backed triggers.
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
