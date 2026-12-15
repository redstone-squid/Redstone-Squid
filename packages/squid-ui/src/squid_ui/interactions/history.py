"""Bind a toolbar to the undo and redo offered by one render."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal, Self, override

from squid_ui.content.text import TextLike
from squid_ui.interactions import ActionEvent
from squid_ui.interactions.handlers import _HandlerBinder, _HandlerComposition

if TYPE_CHECKING:
    from squid_ui.runtime.histories import History, HistoryRequest, HistoryResult


@dataclass(frozen=True, slots=True, kw_only=True)
class HistoryEvent[ContextT = object](ActionEvent[ContextT]):
    """The result of a bound operation, delivered after the reversal and any refresh."""

    direction: Literal["undo", "redo"]
    result: HistoryResult


type _Perform = Callable[[HistoryRequest], Awaitable[HistoryResult]]
type _Report[ContextT] = Callable[[HistoryEvent[ContextT]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class _Direction[ContextT](_HandlerComposition):
    request: HistoryRequest
    perform: _Perform | None
    on_result: _Report[ContextT] | None

    @property
    def label(self) -> TextLike | None:
        return self.request.label

    @property
    def available(self) -> bool:
        return self.request.available

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        if self.on_result is None:
            return self
        callback = binder.callback(self.on_result)
        return self if callback is self.on_result else replace(self, on_result=callback)

    async def __call__(self, event: ActionEvent[ContextT]) -> None:
        result = await self.request.run() if self.perform is None else await self.perform(self.request)
        if self.on_result is None:
            result.unwrap()
        else:
            await self.on_result(event.recast(HistoryEvent, direction=self.request.direction, result=result))


class HistoryControls[ContextT = object]:
    """Build during render and give either direction to a button or a custom handler.

    Each direction has an edit label and availability. To serialize with saves,
    supply a perform callback that awaits request.run() under the editor lock.
    Failures propagate by default. Supply on_result to handle them, for example
    to offer History.delete_conflicted after the reader reviews a conflict.
    """

    def __init__(
        self,
        history: History,
        *,
        enabled: Callable[[], bool] | None = None,
        perform: _Perform | None = None,
        on_result: _Report[ContextT] | None = None,
    ) -> None:
        self.undo = _Direction[ContextT](history.request("undo", enabled=enabled), perform, on_result)
        self.redo = _Direction[ContextT](history.request("redo", enabled=enabled), perform, on_result)
