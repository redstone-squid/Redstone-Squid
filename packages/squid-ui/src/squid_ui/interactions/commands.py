"""Carry dispatch policy with a typed callback through authored controls."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Generic, Self, TypeVar, override

from squid_ui.content.text import TextLike
from squid_ui.interactions import ActionBinding, ActionEvent, ActionEventView, ActionMode, BusySpec
from squid_ui.interactions.guards import Guard
from squid_ui.interactions.handlers import _HandlerBinder, _HandlerComposition

if TYPE_CHECKING:
    from squid_ui.runtime.histories import HistoryRecorder


@dataclass(frozen=True, slots=True)
class CommandPolicy:
    """Admission and feedback applied by the host before the typed handler runs."""

    mode: ActionMode = ActionMode.EXCLUSIVE
    guard: Guard | None = None
    busy: BusySpec | None = None

    def bind[EventT: ActionEvent[Any]](
        self,
        key: str,
        handler: Callable[[EventT], Awaitable[None]],
        *,
        label: TextLike = "",
        guard_path: tuple[str, ...] | None = None,
    ) -> ActionBinding[EventT]:
        return ActionBinding(
            key, handler, self.mode, guard=self.guard, guard_path=guard_path, busy=self.busy, label=label
        )


EventT_contra = TypeVar("EventT_contra", contravariant=True)


@dataclass(frozen=True, slots=True)
class Command(Generic[EventT_contra]):  # noqa: UP046 - a command accepting any action can handle a press.
    """A callback and its dispatch policy. Forward the command to a control factory."""

    handler: Callable[[EventT_contra], Awaitable[None]]
    policy: CommandPolicy


type CommandLike[EventT] = Command[EventT] | Callable[[EventT], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class _Recorded[EventT: ActionEventView[Any]](_HandlerComposition):
    handler: Callable[[EventT], Awaitable[None]]
    history: HistoryRecorder
    label: TextLike

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        handler = binder.callback(self.handler)
        return self if handler is self.handler else replace(self, handler=handler)

    async def __call__(self, event: EventT) -> None:
        # A windowed selection can reject input before reaching the author's callback.
        self.history.record(event.transaction, self.label)
        await self.handler(event)


def command[EventT: ActionEventView[Any]](
    handler: Callable[[EventT], Awaitable[None]],
    *,
    mode: ActionMode = ActionMode.EXCLUSIVE,
    guard: Guard | None = None,
    busy: BusySpec | None = None,
    record: HistoryRecorder | None = None,
    label: TextLike | None = None,
) -> Command[EventT]:
    """Bind policy once for a control a component will render.

    Guards see the incoming press or selection. The handler receives the
    control's typed event. Recording needs an edit label independent of
    whether the same command appears as buttons or a menu.
    """
    if not callable(handler):
        msg = "command requires a callback"
        raise TypeError(msg)
    if record is not None:
        if mode is ActionMode.PARALLEL_READ:
            msg = "a parallel-read command cannot record history"
            raise ValueError(msg)
        if label is None:
            msg = "a recorded command needs a history label"
            raise ValueError(msg)
        handler = _Recorded(handler, record, label)
    elif label is not None:
        msg = "a command label requires a history to record it in"
        raise ValueError(msg)
    return Command(handler, CommandPolicy(mode, guard, busy))
