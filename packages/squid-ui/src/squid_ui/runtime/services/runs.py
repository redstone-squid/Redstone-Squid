"""Managed service declarations and the activation handles observed by their consumers."""

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Generator, Iterable, Iterator
from enum import Enum, auto
from itertools import chain
from typing import TYPE_CHECKING

from squid_reactivity import Reactive
from squid_reactivity.completion import Completion
from squid_ui.runtime.tasks import anyio, task_is_within

if TYPE_CHECKING:
    from squid_ui.runtime.tasks import TaskStatus


class ManagedService(Reactive, ABC):
    """A reactive model with a framework-managed execution lifecycle.

    Like any Reactive subclass, a service can declare state, computed values, and
    resources for consumers to observe. It also implements ``run``, which the
    framework starts and cancels through an explicit owner. Constructing or reading
    the service does not start its work.

    Use ``Component.install`` for shared services or ``Component.own`` for private
    ones. A ``ServiceOwner`` can also run services for an application or session.
    Each instance belongs to one owner for life, but any number of consumers can
    share it. A run ends when ``run`` returns or its owner cancels it. On remount,
    the same instance starts a new run after the previous run finishes cleaning up.

    Reactive state remains readable between runs and follows the usual transaction
    rules: writes inside transactions must target declared state. Readiness and
    ``current_run`` are execution signals; they do not notify reactive readers.

    Keep construction cheap. Acquire subscriptions and connections in ``run`` and
    release them when that run ends. Methods using those resources must check that
    they are available: retaining the service or awaiting readiness does not keep
    them open. See ``run`` for readiness and cancellation-safe cleanup conventions.
    """

    # Ownership and activation are runtime bookkeeping, outside state transactions.
    _reactive_internal_attributes = frozenset({"_service_owner", "_service_run"})

    _service_owner: object | None = None
    _service_run: ServiceRun | None = None

    @property
    def current_run(self) -> ServiceRun | None:
        """Observe the latest activation, or None before activation or after it is released.

        Capture this handle once when waiting on another service. It never switches
        to a later run. Holding it retains that run's outcome, but grants no control
        over its lifetime. Readiness is a milestone, not a lease on live resources.
        """
        return self._service_run

    @abstractmethod
    async def run(self, *, task_status: TaskStatus[None]) -> None:
        """Set up the service, call ``task_status.started()``, then do its work.

        When the component unmounts, its owner cancels this run. Use context managers
        or finally blocks to release the resources it acquired. A later mount runs
        the same service again, after the previous run has finished cleaning up.

        Closing a connection may need to await a response. Since the run is already
        cancelled, put those awaits inside a shielded cancel scope so cleanup can
        finish. Give remote operations a timeout appropriate to the resource::

            connection = await connect()
            try:
                task_status.started()
                await connection.follow_updates()
            finally:
                with anyio.CancelScope(shield=True):
                    with anyio.fail_after(5):
                        await connection.aclose()

        Here the shield lets closing continue after cancellation, and the timeout
        reports a cleanup failure if the connection takes more than five seconds.
        Choose that limit for your connection. If one cleanup step fails, still
        attempt the others; context managers and AsyncExitStack help arrange this.
        Nest child task groups inside the resources they use, so workers finish
        before those resources close.

        Returning ends this run. Returning before calling ``started()`` is a setup
        failure. Register cleanup as each resource is acquired so partial setup can
        unwind too. Work that must finish after the panel disappears belongs to an
        application or session owner that outlives it.
        """


class ServiceRunStatus(Enum):
    """The execution state of one service activation."""

    STARTING = auto()
    READY = auto()
    STOPPING = auto()
    COMPLETED = auto()
    CANCELLED = auto()
    FAILED = auto()


class ServiceRun:
    """Observe one service execution, including its readiness and cleanup.

    Waiting never starts work. The owner starts the execution and controls its
    cancellation; this handle continues to refer to that run after a remount.
    """

    def __init__(self) -> None:
        self._runner_id: int | None = None
        self._scope: anyio.CancelScope | None = None
        self._previous: ServiceRun | None = None
        self._waiting_for: set[ServiceRun] = set()
        self._cancel_on_finish: set[ServiceRun] = set()
        self._cancelled = False
        self._started = False
        self._ready = asyncio.Event()
        self._execution: Completion[ExceptionGroup | None] = Completion()
        self._errors: list[Exception] = []
        self._failure: ExceptionGroup | None = None

    @property
    def status(self) -> ServiceRunStatus:
        """Return the current execution state; terminal states include completed cleanup."""
        if self._execution.done:
            if self._errors:
                return ServiceRunStatus.FAILED
            return ServiceRunStatus.CANCELLED if self._cancelled else ServiceRunStatus.COMPLETED
        if self._cancelled:
            return ServiceRunStatus.STOPPING
        return ServiceRunStatus.READY if self._started else ServiceRunStatus.STARTING

    @property
    def error(self) -> ExceptionGroup | None:
        """Return the terminal failure, or None while running or after successful cleanup."""
        return self._failure

    def __await__(self) -> Generator[object]:
        """Wait for this run and its cleanup, without starting or cancelling it."""
        return self.wait().__await__()

    def started(self, value: None = None) -> None:
        """Mark setup complete, following AnyIO's task status convention."""
        if self._started:
            message = "service signalled readiness more than once"
            raise RuntimeError(message)
        self._started = True
        self._ready.set()

    def _cancel(self, *, after: Iterable[ServiceRun] = ()) -> None:
        """Stop when all the runs that still need this service have finished."""
        if self._execution.done or self._cancelled:
            return
        # A host drains callbacks before stopping services. Waiting in a callback
        # would deadlock when a dependency only stops at host shutdown.
        for dependency in after:
            dependency._cancel_on_finish.add(self)
            self._waiting_for.add(dependency)
        if self._waiting_for:
            return
        self._cancelled = True
        if self._scope is not None:
            self._scope.cancel()

    async def wait(self) -> None:
        """Wait for this run and its cleanup, raising its failure on every failed wait.

        This observes normal completion as well as cancellation. It neither stops
        the service nor consumes the outcome. Cancelling the wait leaves work alone.
        """
        if not self._execution.done and _owns_current_activity((self,)):
            message = "service activity cannot await its own shutdown"
            raise RuntimeError(message)
        failure = await self._execution.wait()
        if failure is not None:
            raise failure.with_traceback(None)

    async def wait_ready(self) -> None:
        """Wait for setup, raising if the run ends before readiness.

        Cancelling this wait leaves the service running. Readiness does not
        guarantee its resources remain available to subsequent operations.
        """
        if not self._ready.is_set() and _owns_current_activity((self,), readiness=True):
            message = "service activity cannot await its own readiness"
            raise RuntimeError(message)
        await self._await_ready()

    async def _await_ready(self) -> None:
        await self._ready.wait()
        if self._cancelled or self._errors or not self._started:
            await self.wait()
            message = "service activation ended before readiness"
            raise RuntimeError(message)

    async def _run(self, service: ManagedService) -> None:
        try:
            await self._execution.run(lambda: self._execute(service), lambda: self._failure)
        finally:
            # Even a failed or independently completed run releases both sides.
            for dependency in self._waiting_for:
                dependency._cancel_on_finish.discard(self)
            self._waiting_for.clear()
            for dependent in self._cancel_on_finish:
                dependent._waiting_for.remove(self)
                dependent._cancel()
            self._cancel_on_finish.clear()

    async def _execute(self, service: ManagedService) -> ExceptionGroup | None:
        self._runner_id = anyio.get_current_task().id
        try:
            with anyio.CancelScope() as scope:
                self._scope = scope
                if self._cancelled:
                    scope.cancel()
                if self._previous is not None:
                    await self._previous._execution.wait()
                    self._previous = None
                await anyio.lowlevel.checkpoint()
                await service.run(task_status=self)
                if not self._started:
                    self._errors.append(RuntimeError("service returned without signalling readiness"))
        except Exception as error:
            self._errors.append(error)
        except BaseException:
            self._cancelled = True
            raise
        finally:
            # A quick remove/remount/remove can cancel this run while it's still waiting.
            # Keep it in line so the next run waits for all earlier cleanup to finish.
            with anyio.CancelScope(shield=True):
                if self._previous is not None:
                    await self._previous._execution.wait()
                    self._previous = None
            self._scope = None
            self._runner_id = None
            if self._errors:
                self._failure = ExceptionGroup("service activation failed", self._errors)
            self._ready.set()

        return self._failure


def _shutdown_chain(runs: Iterable[ServiceRun]) -> Iterator[ServiceRun]:
    """Visit unfinished runs and everything their cleanup must wait for."""
    visited: set[ServiceRun] = set()
    pending = list(runs)
    while pending:
        run = pending.pop()
        if run in visited or run._execution.done:
            continue
        visited.add(run)
        yield run
        pending.extend(run._waiting_for)
        if run._previous is not None:
            pending.append(run._previous)


def _owns_current_activity(runs: Iterable[ServiceRun], *, readiness: bool = False) -> bool:
    if readiness:
        # Setup can finish while this run has shutdown dependencies, but cannot
        # start until the previous activation has completely drained.
        starting = tuple(run for run in runs if not run._ready.is_set())
        previous = (run._previous for run in starting if run._previous is not None)
        blocking = chain(starting, _shutdown_chain(previous))
    else:
        blocking = _shutdown_chain(runs)
    return task_is_within({run._runner_id for run in blocking if run._runner_id is not None})


async def _wait_ready(runs: tuple[ServiceRun, ...]) -> None:
    """Wait for setup in parallel so any failure can wake the caller promptly."""
    pending = tuple(run for run in runs if run.status not in (ServiceRunStatus.READY, ServiceRunStatus.COMPLETED))
    if not pending:
        return
    # Check the calling task once, before spawning any waiter tasks.
    if _owns_current_activity(pending, readiness=True):
        message = "service activity cannot await its own readiness"
        raise RuntimeError(message)

    async with anyio.create_task_group() as tasks:
        for run in pending:
            tasks.start_soon(run._await_ready)
