"""One supervised shutdown and the result shared by all its observers."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from traceback import format_tb

import anyio

from squid_reactivity.completion import Completion
from squid_reactivity.transactions import current_transaction
from squid_ui.runtime.services import UIExecutionHost
from squid_ui.runtime.tasks import task_is_within

_logger = logging.getLogger(__name__)


async def cleanup_outside_action(work: Callable[[], Awaitable[None]], host: UIExecutionHost | None) -> None:
    """Run failed-opening cleanup without inheriting its caller's pending transaction.

    Inside an action the host owns the work; cancelling the waiter does not cancel cleanup.
    Outside an action, cleanup runs in the caller's existing cancellation scope.
    """
    if current_transaction() is None or host is None:
        await work()
        return
    done = Completion[Exception | None]()

    async def cleanup() -> None:
        error: Exception | None = None
        try:
            await work()
        except Exception as caught:
            error = caught
        finally:
            done.resolve(error)

    host.start_cleanup(cleanup)
    error = await done.wait()
    if error is not None:
        raise error


def _clear_failure_frames(error: BaseException) -> None:
    """Keep locations for diagnostics without retaining finished callbacks and their locals."""
    pending = [error]
    seen: set[int] = set()
    while pending:
        failure = pending.pop()
        if id(failure) in seen:
            continue
        seen.add(id(failure))
        # Even a cleared frame keeps its function and its closure alive.
        if failure.__traceback__ is not None:
            locations = "".join(format_tb(failure.__traceback__)).rstrip()
            failure.add_note(f"Shutdown traceback (most recent call last):\n{locations}")
            failure.__traceback__ = None
        if isinstance(failure, BaseExceptionGroup):
            pending.extend(failure.exceptions)
        if failure.__cause__ is not None:
            pending.append(failure.__cause__)
        if failure.__context__ is not None:
            pending.append(failure.__context__)


class Shutdown:
    """Hold one shutdown result; ``wait`` observes completion without owning the work."""

    def __init__(self) -> None:
        self.accepted = False
        self.done = asyncio.Event()
        self.runner: int | None = None
        self.error: Exception | None = None
        self._done_callbacks: list[Callable[[], None]] = []

    def add_done_callback(self, callback: Callable[[], None]) -> None:
        """Release ownership after cleanup and callbacks have settled, including failures."""
        if self.done.is_set():
            callback()
        else:
            self._done_callbacks.append(callback)

    def start(self, host: UIExecutionHost | None, work: Callable[[], Awaitable[None]]) -> None:
        """Register one cleanup operation with a running host; later starts are ignored.

        Acceptance happens only after the host accepts the work. Cancelling a waiter does
        not cancel that operation; its stored exception is raised to every later waiter.
        """
        if self.accepted:
            return
        if host is None:
            message = "finishing requires a running UIExecutionHost; pass execution_host when constructing the root"
            raise RuntimeError(message)

        async def run() -> None:
            self.runner = anyio.get_current_task().id
            try:
                await work()
            except Exception as error:
                self.error = error
                _logger.exception("shutdown failed")
                _clear_failure_frames(error)
            finally:
                self.runner = None
                self.done.set()
                callbacks, self._done_callbacks = self._done_callbacks, []
                for callback in callbacks:
                    try:
                        callback()
                    except Exception:
                        _logger.exception("shutdown completion callback failed")

        host.start_cleanup(run)
        self.accepted = True

    def check_wait(self) -> None:
        if self.runner is not None and task_is_within({self.runner}):
            message = "shutdown activity cannot await its own completion; use finish(wait=False)"
            raise RuntimeError(message)

    async def wait(self) -> None:
        self.check_wait()
        await self.done.wait()
        if self.error is not None:
            # Every waiter sees the same failure, without stacking earlier callers.
            raise self.error.with_traceback(None)
