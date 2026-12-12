"""Trace and span lifetimes, including task-local parentage and cancellation."""

import asyncio
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, override

from squid_ui.profiling.model import (
    AttributeValue,
    OperationKind,
    RuntimeSpan,
    RuntimeTrace,
    SpanAttribute,
    SpanId,
    TraceCounter,
    TraceId,
    TraceLink,
    TraceResult,
    TraceStatus,
)
from squid_ui.profiling.recorders import NOOP_DETACHED, NOOP_SPAN, DetachedSpanRecorder, OperationRecorder, SpanRecorder

if TYPE_CHECKING:
    from squid_ui.profiling.profiler import MemoryProfiler

MAX_DETAIL_LENGTH = 240


@dataclass(slots=True)
class MutableSpan:
    span_id: SpanId
    parent_span_id: SpanId | None
    name: str
    started: float
    attributes: tuple[SpanAttribute, ...]
    links: tuple[TraceLink, ...]
    omitted_links: int
    ended: float | None = None
    status: TraceStatus | None = None

    @property
    def duration(self) -> float:
        assert self.ended is not None
        return max(0.0, self.ended - self.started)


@dataclass(slots=True)
class MutableTrace:
    trace_id: TraceId
    root_span_id: SpanId
    operation: OperationKind
    name: str
    started: float
    links: tuple[TraceLink, ...]
    omitted_links: int
    spans: dict[SpanId, MutableSpan] = field(default_factory=dict)
    result: TraceResult | None = None
    deadline_missed: bool = False
    closed: bool = False
    counters: dict[str, int] = field(default_factory=dict)

    @property
    def duration(self) -> float:
        return self.spans[self.root_span_id].duration

    def freeze(self, origin: float) -> RuntimeTrace:
        spans = tuple(
            RuntimeSpan(
                span.span_id,
                span.parent_span_id,
                span.name,
                max(0.0, span.started - self.started),
                span.duration,
                span.status or TraceStatus.ABANDONED,
                span.attributes,
                span.links,
                span.omitted_links,
            )
            for span in self.spans.values()
        )
        return RuntimeTrace(
            self.trace_id,
            self.root_span_id,
            self.operation,
            self.name,
            max(0.0, self.started - origin),
            self.duration,
            self.result or TraceResult(TraceStatus.ABANDONED),
            spans,
            self.links,
            self.omitted_links,
            self.deadline_missed,
            tuple(TraceCounter(name, value) for name, value in self.counters.items()),
        )


@dataclass(frozen=True, slots=True)
class _Current:
    profiler: MemoryProfiler
    trace: MutableTrace
    span_id: SpanId


current_span: ContextVar[_Current | None] = ContextVar("squid_ui_profile_span", default=None)


class _SpanScope(AbstractContextManager[SpanRecorder], SpanRecorder):
    def __init__(
        self,
        profiler: MemoryProfiler,
        trace: MutableTrace,
        parent_span_id: SpanId,
        name: str,
        attributes: Mapping[str, AttributeValue] | None,
        links: Sequence[TraceLink],
    ) -> None:
        self._profiler = profiler
        self._trace = trace
        self._parent_span_id = parent_span_id
        self._name = name
        self._attributes = attributes
        self._links = links
        self._span: MutableSpan | None = None
        self._token: Token[_Current | None] | None = None
        self._fallback = False

    @override
    def __enter__(self) -> SpanRecorder:
        try:
            self._span = self._profiler._start_span(
                self._trace,
                self._parent_span_id,
                self._name,
                self._attributes,
                self._links,
            )
            self._token = current_span.set(_Current(self._profiler, self._trace, self._span.span_id))
        except BaseException:
            self._fallback = True
            self._profiler._note_internal_failure()
        return self

    @override
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: object,
    ) -> None:
        if self._fallback or self._span is None:
            return
        self._reset_context()
        status = _status_for_exception(exc) if exc is not None else self._span.status or TraceStatus.COMPLETED
        self._profiler._finish_span(self._trace, self._span, status)
        return

    @override
    def set_status(self, status: TraceStatus) -> None:
        if self._span is not None:
            self._span.status = status

    @override
    def set_attribute(self, key: str, value: AttributeValue) -> None:
        if self._span is not None:
            self._profiler._set_span_attribute(self._trace, self._span, key, value)

    def _reset_context(self) -> None:
        if self._token is None:
            return
        try:
            current_span.reset(self._token)
        except BaseException:
            self._profiler._note_internal_failure()


class OperationScope(AbstractContextManager[OperationRecorder], OperationRecorder):
    def __init__(
        self,
        profiler: MemoryProfiler,
        operation: OperationKind,
        name: str,
        attributes: Mapping[str, AttributeValue] | None,
        links: Sequence[TraceLink],
        started: float | None,
    ) -> None:
        self._profiler = profiler
        self._operation = operation
        self._name = name
        self._attributes = attributes
        self._links = links
        self._started = started
        self._trace: MutableTrace | None = None
        self._token: Token[_Current | None] | None = None
        self._fallback = False

    @override
    def __enter__(self) -> OperationRecorder:
        try:
            self._trace = self._profiler._start_trace(
                self._operation,
                self._name,
                self._attributes,
                self._links,
                self._started,
            )
            self._token = current_span.set(_Current(self._profiler, self._trace, self._trace.root_span_id))
        except BaseException:
            self._fallback = True
            self._profiler._note_internal_failure()
        return self

    @override
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: object,
    ) -> None:
        if self._fallback or self._trace is None:
            return

        self._reset_context()

        if exc is not None:
            status = _status_for_exception(exc)
            detail = (
                None
                if status is not TraceStatus.FAILED
                else f"{type(exc).__module__}.{type(exc).__qualname__}"[:MAX_DETAIL_LENGTH]
            )
            dispatch = None if self._trace.result is None else self._trace.result.dispatch
            presentation = None if self._trace.result is None else self._trace.result.presentation
            result = TraceResult(status, detail, dispatch, presentation)
        else:
            result = self._trace.result or TraceResult(TraceStatus.COMPLETED)
        self._profiler._finish_trace(self._trace, result)
        return

    @override
    def span(
        self,
        name: str,
        *,
        attributes: Mapping[str, AttributeValue] | None = None,
        links: Sequence[TraceLink] = (),
    ) -> AbstractContextManager[SpanRecorder]:
        if self._trace is None or self._fallback or self._trace.closed:
            return NOOP_SPAN
        current = current_span.get()
        parent = (
            current.span_id
            if current is not None and current.profiler is self._profiler and current.trace is self._trace
            else self._trace.root_span_id
        )
        return _SpanScope(self._profiler, self._trace, parent, name, attributes, links)

    @override
    def set_result(self, result: TraceResult) -> None:
        if self._trace is not None and not self._trace.closed:
            self._trace.result = result

    @override
    def mark_deadline_missed(self) -> None:
        if self._trace is not None and not self._trace.closed:
            self._trace.deadline_missed = True

    @override
    def increment(self, name: str, amount: int = 1) -> None:
        if self._trace is not None and not self._fallback and not self._trace.closed:
            self._profiler._increment_counter(self._trace, name, amount)

    @override
    def start_span(
        self,
        name: str,
        *,
        attributes: Mapping[str, AttributeValue] | None = None,
        links: Sequence[TraceLink] = (),
    ) -> DetachedSpanRecorder:
        if self._trace is None or self._fallback or self._trace.closed:
            return NOOP_DETACHED
        current = current_span.get()
        parent = (
            current.span_id
            if current is not None and current.profiler is self._profiler and current.trace is self._trace
            else self._trace.root_span_id
        )
        try:
            span = self._profiler._start_span(self._trace, parent, name, attributes, links)
        except BaseException:
            self._profiler._note_internal_failure()
            return NOOP_DETACHED
        return _DetachedSpan(self._profiler, self._trace, span)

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
        if self._trace is None or self._fallback or self._trace.closed:
            return
        current = current_span.get()
        parent = (
            current.span_id
            if current is not None and current.profiler is self._profiler and current.trace is self._trace
            else self._trace.root_span_id
        )
        self._profiler._record_span(self._trace, parent, name, duration, status, attributes, links)

    def _reset_context(self) -> None:
        if self._token is None:
            return
        try:
            current_span.reset(self._token)
        except BaseException:
            self._profiler._note_internal_failure()


class _DetachedSpan(DetachedSpanRecorder):
    """A manually recorded span whose lifetime ends when ``finish`` records it."""

    def __init__(self, profiler: MemoryProfiler, trace: MutableTrace, span: MutableSpan) -> None:
        self._profiler = profiler
        self._trace = trace
        self._span = span
        self._finished = False

    @override
    def set_status(self, status: TraceStatus) -> None:
        if not self._finished and not self._trace.closed:
            self._span.status = status

    @override
    def set_attribute(self, key: str, value: AttributeValue) -> None:
        if not self._finished:
            self._profiler._set_span_attribute(self._trace, self._span, key, value)

    @override
    def finish(self, status: TraceStatus = TraceStatus.COMPLETED) -> None:
        if self._finished or self._trace.closed:
            return
        self._finished = True
        self._profiler._finish_span(self._trace, self._span, self._span.status or status)


def _status_for_exception(error: BaseException | None) -> TraceStatus:
    if error is None:
        return TraceStatus.COMPLETED
    if isinstance(error, asyncio.CancelledError):
        return TraceStatus.CANCELLED
    if isinstance(error, BaseExceptionGroup) and any(
        _status_for_exception(nested) is TraceStatus.CANCELLED for nested in error.exceptions
    ):
        return TraceStatus.CANCELLED
    return TraceStatus.FAILED
