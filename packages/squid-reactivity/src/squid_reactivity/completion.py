"""Share an asynchronous result without letting one waiter cancel other waiters."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from squid_reactivity._errors import ReactiveCycleError
from squid_reactivity._runtime import _runtime
from squid_reactivity._tracking import FRAME


class Completion[ValueT]:
    """A result that its owner can resolve or cancel once.

    The first resolve, cancel, wait, or run call binds it to the running event loop.
    Cancelling a waiter leaves the shared result available to other waiters.
    """

    def __init__(self) -> None:
        self._future: asyncio.Future[ValueT] | None = None
        self._started = False
        self._owner: asyncio.Task[Any] | None = None
        self._binding: object | None = None

    @property
    def done(self) -> bool:
        """Whether the result has been resolved or cancelled."""
        return self._future is not None and self._future.done()

    @property
    def cancelled(self) -> bool:
        """Whether the owner cancelled the result before resolving it."""
        return self._future is not None and self._future.cancelled()

    def resolve(self, value: ValueT) -> None:
        """Set the result, or do nothing if it has already resolved or been cancelled."""
        future = self._bound()
        if not future.done():
            future.set_result(value)

    def cancel(self) -> None:
        """Cancel the shared result and wake waiters with CancelledError."""
        future = self._bound()
        if not future.done():
            future.cancel()

    async def wait(self) -> ValueT:
        """Wait without letting a cancelled joiner cancel every other observer."""
        future = self._bound()
        task = asyncio.current_task()
        if task is None or future.done():
            return await asyncio.shield(future)

        # The evaluation stack detects recursive calls in one task. Independently
        # started loads have separate stacks, so also follow their active waits.
        path: list[str] = []
        target: Completion[Any] | None = self
        while target is not None and target._owner is not None and not target.done:
            path.append(str(target._binding))
            if target._owner is task:
                raise ReactiveCycleError((*path, path[0]))
            target = _runtime.waits.get(id(target._owner))

        # A waiter can arrive before run() assigns an owner. Its edge still
        # matters if the eventual owner tries to join the waiting task.
        _runtime.waits[id(task)] = self
        try:
            return await asyncio.shield(future)
        finally:
            _runtime.waits.pop(id(task), None)

    async def run(self, work: Callable[[], Awaitable[ValueT]], result: Callable[[], ValueT]) -> ValueT:
        """Do `work` in this task, or wait for the task already doing it.

        The first caller runs `work` and resolves with `result()` when it ends, even if
        interrupted; `work` may cancel this completion first to make cancellation the
        outcome. If `result()` itself raises, observers are cancelled.
        Later callers wait and then return `result()`. Waiting never starts work.
        """
        if self._started:
            if not self.done:
                await self.wait()
            return result()
        self._started = True
        self._owner = asyncio.current_task()
        stack = FRAME.get().stack
        self._binding = stack[-1] if stack else getattr(work, "__qualname__", "Completion.run")
        try:
            return await work()
        finally:
            self._owner = self._binding = None
            try:
                value = result()
            except BaseException:
                self.cancel()
                raise
            self.resolve(value)

    def _bound(self) -> asyncio.Future[ValueT]:
        if self._future is None:
            self._future = asyncio.get_running_loop().create_future()
        return self._future


__all__ = ["Completion"]
