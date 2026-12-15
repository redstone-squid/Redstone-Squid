"""Supervise service activations, post-commit operations and cleanup in one application task group."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextvars import Context, copy_context
from typing import TYPE_CHECKING

from squid_reactivity.diagnostics import copy_event_observers
from squid_ui.runtime.services.runs import ManagedService, ServiceRun
from squid_ui.runtime.tasks import anyio, task_is_within

if TYPE_CHECKING:
    from squid_ui.runtime.tasks import TaskGroup, TaskStatus

_logger = logging.getLogger(__name__)
type ServiceFailure = Callable[[Exception], Awaitable[None]]


class UIExecutionHost:
    """Supervise UI activity until ``close`` or cancellation drains the host.

    Start ``host.run`` in an application task group before opening panels. The host
    runs owned services, post-commit operations, and shutdown work. Closure drains
    accepted operations and cleanup before cancelling remaining service runs.
    """

    def __init__(self) -> None:
        self._tasks: TaskGroup | None = None
        self._runner_id: int | None = None
        self._runs: set[ServiceRun] = set()
        self._pending_callbacks = 0
        self._callbacks_done = asyncio.Event()
        self._callbacks_done.set()
        self._context = Context()
        self._closed = False
        self._stop = asyncio.Event()
        self._done = asyncio.Event()

    def _require_running(self) -> TaskGroup:
        if self._closed or self._tasks is None:
            msg = "UI activity requires a running UIExecutionHost"
            raise RuntimeError(msg)
        return self._tasks

    async def run(self, *, task_status: TaskStatus[None] | None = None) -> None:
        """Serve owners inside the caller's task group.

        Use ``await tasks.start(host.run)`` to wait until the host is ready. Services
        inherit the context from this call. Pass any interaction-specific inputs to the
        service explicitly.
        """

        if self._tasks is not None or self._closed:
            msg = "UI execution host is already running or closed"
            raise RuntimeError(msg)
        self._runner_id = anyio.get_current_task().id
        try:
            async with anyio.create_task_group() as tasks:
                self._tasks = tasks
                self._context = copy_context()
                if task_status is not None:
                    task_status.started()
                try:
                    await self._stop.wait()
                finally:
                    self._closed = True
                    with anyio.CancelScope(shield=True):
                        # A service can submit cleanup after the wakeup but before we resume.
                        while self._pending_callbacks:
                            await self._callbacks_done.wait()
                    for run in tuple(self._runs):
                        run._cancel()
        finally:
            self._tasks = None
            self._runner_id = None
            self._context = Context()
            self._closed = True
            self._done.set()

    async def close(self) -> None:
        """Drain accepted operations and cleanup, then stop services and await error handlers."""
        if self._runner_id is not None and task_is_within({self._runner_id}):
            msg = "service activity cannot close its own host"
            raise RuntimeError(msg)
        self._closed = True
        self._stop.set()
        if self._tasks is not None:
            await self._done.wait()

    def start_operation(self, operation: Callable[[], Awaitable[None]]) -> None:
        """Accept an operation while open and run it to completion under the host.

        The callback inherits the host context and the submitting scope's diagnostic
        observers, and is shielded from cancellation.
        Closing the host waits for accepted operations; even host-owned callers
        cannot submit new operations once closure begins. Bound waits that may stall.
        Failures are logged without cancelling unrelated work. Callers needing an
        outcome should capture it in their callback, as PostCommitOperation does.
        """
        self._submit(self._require_running(), operation, kind="operation")

    def start_cleanup(self, cleanup: Callable[[], Awaitable[None]]) -> None:
        """Supervise accepted cleanup, including when its initiating caller is cancelled.

        The callback inherits the host context and the submitting scope's diagnostic
        observers, and runs shielded from cancellation.
        It should bound resource-specific operations that may stall. Closing the
        host waits for accepted callbacks before cancelling remaining service runs.
        Activity already running on this host may submit further cleanup while the
        host drains; other callers must submit before host closure begins. This
        permission never extends to starting new operations. Failures are logged
        without cancelling unrelated work.
        """
        tasks = self._tasks
        if tasks is None or (self._closed and (self._runner_id is None or not task_is_within({self._runner_id}))):
            message = "cleanup requires a running UIExecutionHost"
            raise RuntimeError(message)
        self._submit(tasks, cleanup, kind="cleanup")

    def _submit(self, tasks: TaskGroup, callback: Callable[[], Awaitable[None]], *, kind: str) -> None:
        copy_event_observers(self._context).run(tasks.start_soon, self._run_callback, callback, kind)
        self._pending_callbacks += 1
        self._callbacks_done.clear()

    async def _run_callback(self, callback: Callable[[], Awaitable[None]], kind: str) -> None:
        try:
            with anyio.CancelScope(shield=True):
                await callback()
        except Exception:
            _logger.exception("host %s failed", kind)
        finally:
            self._pending_callbacks -= 1
            if not self._pending_callbacks:
                self._callbacks_done.set()

    def _start(
        self, service: ManagedService, previous: ServiceRun | None, on_error: ServiceFailure | None
    ) -> ServiceRun:
        tasks = self._require_running()
        run = ServiceRun()
        if previous is not None and not previous._execution.done:
            run._previous = previous
        service._service_run = run
        self._runs.add(run)
        # Mounting can happen inside an interaction transaction. Start from the host's
        # context so the service can keep working after that transaction ends.
        self._context.run(tasks.start_soon, self._serve, service, run, on_error)
        return run

    async def _serve(
        self,
        service: ManagedService,
        run: ServiceRun,
        on_error: ServiceFailure | None,
    ) -> None:
        try:
            await run._run(service)
        finally:
            # The run is done now, so an error handler can finish its message root and
            # wait for service cleanup. Shield reporting so host shutdown lets it finish.

            try:
                with anyio.CancelScope(shield=True):
                    if run._errors:
                        error = ExceptionGroup("owned service failed", run._errors)
                        if on_error is None:
                            _logger.error("owned service failed", exc_info=error)
                        else:
                            try:
                                await on_error(error)
                            except Exception:
                                _logger.exception("owned service failure handler failed")
            finally:
                self._runs.discard(run)
