"""Progress and deadlines for a claimed record rebuild."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from threading import Lock
from time import monotonic

import anyio

from squid.core.builds.domain.models import BuildKind
from squid.core.observability import record_gauge
from squid.core.records.errors import RecordRebuildTimeoutError

_IDLE_TIMEOUT = 15 * 60
_RUN_TIMEOUT = 4 * 60 * 60
_SAMPLE_INTERVAL = 15


@dataclass(frozen=True, slots=True)
class _Checkpoint:
    phase: str
    at: float


class _RebuildProgress:
    def __init__(self) -> None:
        self.started_at = monotonic()
        self.latest = _Checkpoint("capturing inputs", self.started_at)
        # Computation checkpoints run on a worker thread. Publication and the
        # watchdog run on the event loop.
        self.lock = Lock()

    def timeout(self, now: float, latest: _Checkpoint) -> str | None:
        if now - self.started_at >= _RUN_TIMEOUT:
            return f"Record rebuild exceeded its runtime deadline while {latest.phase}"
        if now - latest.at >= _IDLE_TIMEOUT:
            return f"Record rebuild stopped making progress while {latest.phase}"
        return None

    def advance(self, phase: str) -> None:
        with self.lock:
            now = monotonic()
            if error := self.timeout(now, self.latest):
                raise RecordRebuildTimeoutError(error)
            self.latest = _Checkpoint(phase, now)

    async def watch(self, kind: BuildKind, scope: anyio.CancelScope) -> None:
        while True:
            with self.lock:
                now = monotonic()
                latest = self.latest
            attributes = {"squid.build.kind": kind.value}
            record_gauge("squid.records.active_rebuild_age", now - self.started_at, attributes=attributes)
            record_gauge("squid.records.active_rebuild_progress_age", now - latest.at, attributes=attributes)
            if self.timeout(now, latest):
                scope.cancel()
                return
            await anyio.sleep(_SAMPLE_INTERVAL)


_current_rebuild: ContextVar[_RebuildProgress | None] = ContextVar("record_rebuild_progress", default=None)


def record_rebuild_checkpoint(phase: str) -> None:
    """Report completed work from the event loop or the computation thread."""
    if progress := _current_rebuild.get():
        progress.advance(phase)


@asynccontextmanager
async def monitor_record_rebuild(kind: BuildKind) -> AsyncGenerator[None]:
    """Cancel overdue async work and enforce the same deadline at thread checkpoints."""
    progress = _RebuildProgress()
    error: Exception | None = None
    with _current_rebuild.set(progress):
        try:
            with anyio.CancelScope() as scope:
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(progress.watch, kind, scope)
                    try:
                        yield
                    except Exception as exc:
                        # Keep the original error for the queue's retry record.
                        error = exc
                    finally:
                        tasks.cancel_scope.cancel()
            if scope.cancel_called:
                with progress.lock:
                    timeout = progress.timeout(monotonic(), progress.latest)
                raise RecordRebuildTimeoutError(timeout or "Record rebuild exceeded its deadline")
            if error is not None:
                raise error
        finally:
            attributes = {"squid.build.kind": kind.value}
            record_gauge("squid.records.active_rebuild_age", 0, attributes=attributes)
            record_gauge("squid.records.active_rebuild_progress_age", 0, attributes=attributes)
