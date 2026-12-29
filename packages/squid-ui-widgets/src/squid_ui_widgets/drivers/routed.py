"""Render a state machine using the host's routes."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from squid_ui.authoring.semantic import (
    Action,
    Choice,
    Choices,
    Document,
    DocumentLike,
    Emphasis,
    LayoutNode,
    List,
    Paginated,
    Scope,
    Tone,
)
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.text import TextLike
from squid_ui.factories import (
    action,
    choices,
)
from squid_ui.interactions.forms import FormLike
from squid_ui.pages import RoutedPage
from squid_ui.palette import Role
from squid_ui.routing import RouteRef
from squid_ui.runtime.definition import Component
from squid_ui.target_types import RenderTarget
from squid_ui_widgets.drivers.contracts import FormValues, RouteEncoder, StateMachine, TransitionRoute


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
    chrome: Chrome = default_chrome
    jump_route: Callable[[TransitionRoute[StateT], int, int], RouteRef] | None = None
    """Encode a page-form button from its input transition, current page, and page count.

    The host presents ``page_jump_form(page, pages)``, validates against current
    data, and transitions with ``values=(str(submitted_page - 1),)``. Encoding
    must be deterministic and safe to repeat during planning.
    """

    def render(
        self, machine: StateMachine[StateT, RenderTargetT, ContextT], state: StateT
    ) -> DocumentLike[RenderTargetT, ContextT]:
        """Render `state` with route-backed controls."""
        controls = _RoutedControls(machine, state, self.route, self.chrome, self.jump_route)
        document = Document.of(machine.render(state, controls))
        return replace(document, children=(Scope(document.children, key=machine.key),))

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
        jump_route: Callable[[TransitionRoute[StateT], int, int], RouteRef] | None,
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
        navigation: bool = False,
    ) -> Action:
        """Encode the deterministic next state into a routed control."""
        del navigation  # Routes carry their next state, so no press is ever stale.
        next_state = self.machine.transition(self.current, action_name)
        route = self.route(TransitionRoute(action_name, next_state, "next"))
        return action(label, route, key=key, tone=tone, emphasis=emphasis, available=available)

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
    ) -> Choices[Any]:
        """Encode an input-phase route for a choice control."""
        del navigation
        route = self.route(TransitionRoute(action_name, self.current, "input"))
        return choices(
            *entries,
            on_change=route,
            key=key,
            selection=selected,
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
    ) -> Action:
        """Encode an input-phase route for a form trigger."""
        del spec
        route = self.route(TransitionRoute(action_name, self.current, "input"))
        return action(label, route, key=key, tone=tone, emphasis=emphasis)

    def paged[NodeT: List | Paginated[Any, Any]](self, node: NodeT, action_name: str, *, page: int) -> NodeT:
        def turn(target: int) -> RouteRef:
            next_state = self.machine.transition(self.current, action_name, values=(str(target),))
            return self.route(TransitionRoute(action_name, next_state, "next"))

        def seek() -> RouteRef:
            return self.route(TransitionRoute(action_name, self.current, "input"))

        jump_route = self.jump_route

        def jump(current_page: int, pages: int) -> RouteRef:
            assert jump_route is not None
            return jump_route(TransitionRoute(action_name, self.current, "input"), current_page, pages)

        owner = RoutedPage(page, turn, seek, jump if jump_route is not None else None)
        return replace(node, page=owner)
