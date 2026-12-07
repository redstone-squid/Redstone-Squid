"""Record background registration without starting gateway or database work."""

from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from typing import Any, override

import anyio

from squid.core.actors import ActingContext
from squid.runtime import BackgroundTaskSupervisor, JobHandle
from tests.support.acting import bind_actor


class SchedulingRecorder(BackgroundTaskSupervisor):
    def __init__(self) -> None:
        super().__init__()
        self.starts: list[tuple[Coroutine[Any, Any, None], str]] = []
        self.periodic: list[tuple[str, float]] = []

    @override
    def start(self, coroutine: Coroutine[Any, Any, None], *, name: str) -> JobHandle:
        self.starts.append((coroutine, name))
        coroutine.close()
        return self._finished(name)

    @override
    def start_periodic(
        self,
        operation: Callable[[ActingContext], Awaitable[None]],
        *,
        name: str,
        interval: float,
        run_immediately: bool = True,
    ) -> JobHandle:
        self.periodic.append((name, interval))
        return self._finished(name)

    @staticmethod
    def _finished(name: str) -> JobHandle:
        finished = anyio.Event()
        finished.set()
        return JobHandle(name, anyio.CancelScope(), finished)


@dataclass(frozen=True, slots=True)
class ServingRuntime[T]:
    """A runtime double that opens the same `application` for every acting context.

    Opening points the application's `ActorBound` doubles at the context's actor.
    """

    application: T

    def open(self, context: ActingContext) -> T:
        bind_actor(self.application, context.effective)
        return self.application
