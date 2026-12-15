"""Carry dispatch policy with a typed callback through authored controls."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Generic, Self, TypeVar, override

from squid_ui.content.text import Text, TextLike
from squid_ui.interactions import ActionBinding, ActionEvent, ActionEventView, ActionMode, BusySpec
from squid_ui.interactions.guards import Guard
from squid_ui.interactions.handlers import _HandlerBinder, _HandlerComposition

if TYPE_CHECKING:
    from squid_reactivity.transactions import Transaction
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
class Recording:
    """A history or projection with an edit label independent of the control's caption."""

    history: HistoryRecorder
    label: TextLike

    def __post_init__(self) -> None:
        # Relabeling a recorder must replace its earlier override.
        if isinstance(self.history, Recording):
            object.__setattr__(self, "history", self.history.history)
        if not isinstance(self.label, str):
            object.__setattr__(self, "label", Text(self.label))

    def record(self, transaction: Transaction, label: TextLike = "") -> None:
        """Reserve the edit under the explicit label even if a control supplies its own."""
        self.history.record(transaction, self.label)


@dataclass(frozen=True, slots=True)
class _Recorded[EventT: ActionEventView[Any]](_HandlerComposition):
    handler: Callable[[EventT], Awaitable[None]]
    recording: Recording

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        handler = binder.callback(self.handler)
        return self if handler is self.handler else replace(self, handler=handler)

    async def __call__(self, event: EventT) -> None:
        # A windowed selection can reject input before reaching the author's callback.
        self.recording.record(event.transaction)
        await self.handler(event)


def command[EventT: ActionEventView[Any]](
    handler: Callable[[EventT], Awaitable[None]],
    *,
    mode: ActionMode = ActionMode.EXCLUSIVE,
    guard: Guard | None = None,
    busy: BusySpec | None = None,
    record: Recording | None = None,
) -> Command[EventT]:
    """Bind policy once for a control a component will render.

    Guards see the incoming press or selection. The handler receives the
    control's typed event. Use `record=ui.Recording(edits, "Rename")`
    to give the edit the same name across buttons and menus.
    """
    if not callable(handler):
        msg = "handler must be callable"
        raise TypeError(msg)
    if record is not None:
        if mode is ActionMode.PARALLEL_READ:
            msg = "a parallel-read command cannot record history"
            raise ValueError(msg)
        if not isinstance(record, Recording):
            msg = "a recorded command needs ui.Recording(history, label)"
            raise TypeError(msg)
        handler = _Recorded(handler, record)
    return Command(handler, CommandPolicy(mode, guard, busy))
