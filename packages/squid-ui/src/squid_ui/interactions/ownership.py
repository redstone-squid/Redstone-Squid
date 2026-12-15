"""Choose whether the application or the UI runtime keeps a control's value.

Stateful nodes take an `Ownership` value. With `Controlled`, the application passes the value
on every render and receives changes through an event handler. Layout controls can also
use `Uncontrolled`, which stores the value in `PresentationState` under the node's key.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any, ClassVar

from squid_ui.interactions.commands import Command, CommandLike, CommandPolicy
from squid_ui.interactions.handlers import _HandlerBinder


@dataclass(frozen=True, slots=True)
class Controlled[ValueT, EventT]:
    """Read the value from application state and send requested changes to on_change.

    The handler must update that state if it accepts a change; the supplied value
    remains authoritative on every render.
    """

    value: ValueT
    on_change: Callable[[EventT], Awaitable[None]]
    policy: CommandPolicy = CommandPolicy()

    @staticmethod
    def bind[V, E](value: V, handler: CommandLike[E]) -> Controlled[V, E]:
        """Keep host policy available when a planner adapts the typed callback."""
        if isinstance(handler, Command):
            return Controlled(value, handler.handler, handler.policy)
        return Controlled(value, handler)


@dataclass(frozen=True, slots=True)
class Uncontrolled[ValueT]:
    """Let PresentationState store the value under the node's key.

    The initial value applies whenever that key has no stored value, including after a reset.
    Use Controlled when the author-supplied value must win on every render.
    """

    initial: ValueT
    policy: ClassVar[CommandPolicy] = CommandPolicy()


type Ownership[ValueT, EventT] = Controlled[ValueT, EventT] | Uncontrolled[ValueT]
"""Explicitly choose author-owned values or state stored in the presentation session."""


def layout_owner[ValueT, EventT](value: ValueT, on_change: CommandLike[EventT] | None) -> Ownership[ValueT, EventT]:
    """Keep the layout value in the session when the application supplies no writer."""
    return Uncontrolled(value) if on_change is None else Controlled.bind(value, on_change)


def bind_ownership[OwnerT: Controlled[Any, Any] | Uncontrolled[Any]](
    ownership: OwnerT, binder: _HandlerBinder
) -> OwnerT:
    """Resolve a controlled callback for the frontend that is binding the plan."""

    def bind() -> OwnerT:
        if isinstance(ownership, Controlled):
            callback = binder.callback(ownership.on_change)
            if callback is not ownership.on_change:
                return replace(ownership, on_change=callback)
        return ownership

    return binder.cached(ownership, bind)


__all__ = [
    "Controlled",
    "Ownership",
    "Uncontrolled",
    "bind_ownership",
    "layout_owner",
]
