"""Profiler contracts and reusable inert recorders for disabled instrumentation."""

from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Protocol, override

from squid_ui.profiling.model import (
    AttributeValue,
    OperationKind,
    ProfilerHealth,
    RuntimeSnapshot,
    TraceLink,
    TraceResult,
    TraceStatus,
)

SCHEMA_VERSION = 1


class SpanRecorder(Protocol):
    """Controls the status of the current span."""

    def set_status(self, status: TraceStatus) -> None: ...

    def set_attribute(self, key: str, value: AttributeValue) -> None: ...


class DetachedSpanRecorder(SpanRecorder, Protocol):
    """A manually finished span for work that overlaps its lexical caller."""

    def finish(self, status: TraceStatus = TraceStatus.COMPLETED) -> None: ...


class OperationRecorder(Protocol):
    """Record nested timing, results, and counters for one operation scope.

    Span context managers follow the current context's parent. Detached spans must be
    finished explicitly; any still open when the operation ends become ABANDONED.
    record_span adds an already-measured duration in seconds without changing context.
    """

    def span(
        self,
        name: str,
        *,
        attributes: Mapping[str, AttributeValue] | None = None,
        links: Sequence[TraceLink] = (),
    ) -> AbstractContextManager[SpanRecorder]: ...

    def set_result(self, result: TraceResult) -> None: ...

    def mark_deadline_missed(self) -> None: ...

    def increment(self, name: str, amount: int = 1) -> None: ...

    def start_span(
        self,
        name: str,
        *,
        attributes: Mapping[str, AttributeValue] | None = None,
        links: Sequence[TraceLink] = (),
    ) -> DetachedSpanRecorder: ...

    def record_span(
        self,
        name: str,
        duration: float,
        *,
        status: TraceStatus = TraceStatus.COMPLETED,
        attributes: Mapping[str, AttributeValue] | None = None,
        links: Sequence[TraceLink] = (),
    ) -> None: ...


class Profiler(Protocol):
    """Runtime tracing seam accepted by framework owners."""

    def operation(
        self,
        operation: OperationKind,
        *,
        name: str = "",
        attributes: Mapping[str, AttributeValue] | None = None,
        links: Sequence[TraceLink] = (),
        started: float | None = None,
    ) -> AbstractContextManager[OperationRecorder]: ...

    def capture_link(self) -> TraceLink | None: ...

    def snapshot(self) -> RuntimeSnapshot: ...

    def clear(self) -> None: ...


class _NoOpSpan(AbstractContextManager[SpanRecorder]):
    @override
    def __enter__(self) -> SpanRecorder:
        return self

    @override
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: object,
    ) -> None:
        return None

    def set_status(self, status: TraceStatus) -> None:
        pass

    def set_attribute(self, key: str, value: AttributeValue) -> None:
        pass


class _NoOpOperation(AbstractContextManager[OperationRecorder], OperationRecorder):
    """An inert operation recorder with the same context-manager result type as real operations."""

    @override
    def __enter__(self) -> OperationRecorder:
        return self

    @override
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: object,
    ) -> None:
        return None

    @override
    def span(
        self,
        name: str,
        *,
        attributes: Mapping[str, AttributeValue] | None = None,
        links: Sequence[TraceLink] = (),
    ) -> AbstractContextManager[SpanRecorder]:
        return NOOP_SPAN

    @override
    def set_result(self, result: TraceResult) -> None:
        pass

    @override
    def mark_deadline_missed(self) -> None:
        pass

    @override
    def increment(self, name: str, amount: int = 1) -> None:
        pass

    @override
    def start_span(
        self,
        name: str,
        *,
        attributes: Mapping[str, AttributeValue] | None = None,
        links: Sequence[TraceLink] = (),
    ) -> DetachedSpanRecorder:
        return NOOP_DETACHED

    @override
    def record_span(
        self,
        name: str,
        duration: float,
        *,
        status: TraceStatus = TraceStatus.COMPLETED,
        attributes: Mapping[str, AttributeValue] | None = None,
        links: Sequence[TraceLink] = (),
    ) -> None:
        pass


class _NoOpDetachedSpan(_NoOpSpan, DetachedSpanRecorder):
    """A detached no-op span whose inert lifetime ends when ``finish`` is called."""

    @override
    def finish(self, status: TraceStatus = TraceStatus.COMPLETED) -> None:
        pass


NOOP_SPAN = _NoOpSpan()
NOOP_DETACHED = _NoOpDetachedSpan()
_NOOP = _NoOpOperation()
NOOP_OPERATION: OperationRecorder = _NOOP
"""An inert recorder for code that runs outside any profiled operation."""


class NoOpProfiler:
    """Return inert recorders and a fixed empty snapshot without retaining instrumentation."""

    def operation(
        self,
        operation: OperationKind,
        *,
        name: str = "",
        attributes: Mapping[str, AttributeValue] | None = None,
        links: Sequence[TraceLink] = (),
        started: float | None = None,
    ) -> AbstractContextManager[OperationRecorder]:
        return _NOOP

    def capture_link(self) -> TraceLink | None:
        return None

    def snapshot(self) -> RuntimeSnapshot:
        epoch = datetime.fromtimestamp(0, UTC)
        return RuntimeSnapshot(
            SCHEMA_VERSION,
            "disabled",
            epoch,
            epoch,
            0.0,
            0.0,
            (),
            (),
            (),
            (),
            (),
            (),
            (),
            (),
            ProfilerHealth(0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        )

    def clear(self) -> None:
        """Discarding disabled diagnostics is already a no-op."""
