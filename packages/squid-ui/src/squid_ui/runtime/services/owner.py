"""Start and retire a set of exclusively owned services across successive activations."""

from collections.abc import Iterable
from dataclasses import dataclass

from squid_ui.runtime.services.host import ServiceFailure, UIExecutionHost
from squid_ui.runtime.services.runs import (
    ManagedService,
    ServiceRun,
    _owns_current_activity,
    _shutdown_chain,
    _wait_ready,
)


@dataclass(frozen=True, slots=True)
class _ShutdownSnapshot:
    """Cancelled runs to await and latest-activation failures to report to one waiter."""

    pending: tuple[ServiceRun, ...]
    observed: frozenset[ServiceRun]


class ServiceOwner:
    """A set of services whose work stops when you call ``cancel``.

    Components use this internally. Applications and sessions can also use it directly.
    Register services with ``own``, then call ``activate`` when they're needed. The owner
    keeps its services between activations, so it can start them again later.

    An activation lasts until ``cancel``, even if individual runs return or fail sooner.
    After cancelling, call ``wait`` to wait for cleanup.
    """

    def __init__(self) -> None:
        self._token = object()
        self._services: list[ManagedService] = []
        self._current: dict[int, ServiceRun] = {}
        self._retired: list[ServiceRun] = []
        self._sealed = False
        self._active = False
        self._host: UIExecutionHost | None = None

    def own[T: ManagedService](self, service: T) -> T:
        """Take ownership of a service and return it for convenient assignment.

        Register services before the first activation. Registering the same instance
        again is fine; registering one that belongs to another owner raises an error.
        """
        self.own_all((service,))
        return service

    def own_all(self, services: tuple[ManagedService, ...]) -> None:
        """Check the whole set before claiming any service in it."""
        for service in services:
            if service._service_owner is self._token:
                continue
            if self._sealed:
                msg = "service ownership declarations are already sealed"
                raise RuntimeError(msg)
            if service._service_owner is not None:
                msg = "service already belongs to another owner"
                raise RuntimeError(msg)
        for service in services:
            if service._service_owner is None:
                service._service_owner = self._token
                self._services.append(service)

    def seal(self) -> None:
        """Finish registration. Called before rendering or starting services."""
        self._sealed = True

    def activate(self, host: UIExecutionHost, *, on_error: ServiceFailure | None = None) -> None:
        """Start each service, or keep its current run if this owner is already active.

        New runs wait for previous cleanup. Repeated activation keeps the original
        runs and error handler, even after they finish. Cancel first to restart or
        move to another host; use ``wait_ready`` to await setup.

        Args:
            host: A running host to supervise the services.
            on_error: Called after a failed run has finished cleaning up. By default,
                the host logs the error. ``wait`` also reports errors to its caller.
        """
        host._require_running()
        if self._active:
            if self._host is not host:
                msg = "cancel the active service owner before activating it on another host"
                raise RuntimeError(msg)
            return
        self.seal()
        self._retired = [run for run in self._retired if not run._execution.done]
        self._active = True
        self._host = host
        for service in self._services:
            self._current[id(service)] = host._start(service, self._current.get(id(service)), on_error)

    @property
    def active(self) -> bool:
        """Whether the owner has been activated and not cancelled since."""
        return self._active

    def cancel(self, *, after: Iterable[ServiceOwner] = ()) -> None:
        """Ask all current runs to stop. The services stay registered for reuse.

        Args:
            after: Owners whose current and cancelled runs must finish cleanup before
                these runs are asked to stop, so they can keep using these services.
                A dependency cycle raises ValueError and leaves the owner active.
        """
        if not self._active:
            return
        self._cancel_after_runs({run for owner in after for run in owner._unfinished_runs()})

    def _cancel_after_runs(self, dependencies: set[ServiceRun], *, inferred: bool = False) -> None:
        runs = {run for run in self._current.values() if not run._execution.done}
        if dependencies and runs:
            cycles = {dependency for dependency in dependencies if not runs.isdisjoint(_shutdown_chain((dependency,)))}
            if cycles and not inferred:
                message = "a service owner cannot wait for itself through its shutdown dependencies"
                raise ValueError(message)
            dependencies -= cycles
        for run in runs:
            run._cancel(after=dependencies)
        self._active = False
        self._host = None
        self._retired.extend(self._current.values())

    async def wait(self) -> None:
        """Wait for cancelled runs to finish cleaning up.

        This waits for the runs that were cancelled when the call began, reporting
        failures from the owner's latest activation at that point. Earlier runs still
        finish cleanup, but their failures belong to their own observers and the error
        handler. Reactivation does not change what an existing waiter observes.

        Completed waits release the cancelled runs, including failures. Concurrent
        waiters each receive their captured results. Cancelling a wait leaves cleanup
        running and allows another caller to wait for it.
        """
        snapshot = self._shutdown_snapshot()
        if _owns_current_activity(snapshot.pending):
            message = "service activity cannot await its own owner's shutdown"
            raise RuntimeError(message)
        await self._wait(snapshot)

    def _shutdown_snapshot(self) -> _ShutdownSnapshot:
        return _ShutdownSnapshot(tuple(self._retired), frozenset(self._current.values()))

    def _unfinished_runs(self) -> tuple[ServiceRun, ...]:
        return tuple(run for run in (*self._current.values(), *self._retired) if not run._execution.done)

    async def _wait(self, snapshot: _ShutdownSnapshot) -> None:
        # The owner or lifecycle has already checked the whole batch for self-waits.
        errors: list[Exception] = []
        for run in snapshot.pending:
            failure = await run._execution.wait()
            if failure is not None and run in snapshot.observed:
                errors.append(failure)
        # Only release captured runs. A concurrent remount may have replaced them.
        released = set(snapshot.pending)
        self._retired = [run for run in self._retired if run not in released]
        self._current = {key: run for key, run in self._current.items() if run not in released}
        for service in self._services:
            if service._service_run is not None and service._service_run in released:
                service._service_run = None
        if errors:
            msg = "owned services failed"
            raise ExceptionGroup(msg, errors)

    async def wait_ready(self) -> None:
        """Wait for the current runs to finish setup.

        An error ends the wait. The other services keep running until the owner or its
        error handler cancels them. Cancelling the wait also leaves the services running.
        The wait observes the current runs when it begins; it never follows a remount.
        A service cannot wait for its own readiness before signalling it.
        """
        await _wait_ready(self._active_runs())

    def _active_runs(self) -> tuple[ServiceRun, ...]:
        if not self._active:
            msg = "service owner is not active"
            raise RuntimeError(msg)
        return tuple(self._current.values())
