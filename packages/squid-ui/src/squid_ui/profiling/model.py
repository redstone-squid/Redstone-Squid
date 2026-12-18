"""Immutable snapshots of operation traces, their timed spans, and aggregate statistics.

RuntimeTrace describes a completed operation and its parent-linked RuntimeSpan values.
RuntimeSnapshot combines retained traces with unfinished work and timing histograms.
These values can be inspected or exported without reading the profiler's mutable state.
"""

import json
import math
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Annotated, override

from pydantic import PlainSerializer, TypeAdapter


class OperationKind(StrEnum):
    """Framework operation represented by one trace."""

    DISPATCH = "dispatch"
    DELIVERY = "delivery"
    REFRESH = "refresh"
    SEND = "send"
    TOPIC_DELIVERY = "topic_delivery"
    SCHEDULER_DELIVERY = "scheduler_delivery"
    ROUTE_DISPATCH = "route_dispatch"


class TraceStatus(StrEnum):
    """Framework-independent terminal status for an operation or span."""

    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    ABANDONED = "abandoned"


class DispatchDisposition(StrEnum):
    """Terminal result of one mounted action dispatch."""

    MESSAGE_ROOT_FINISHED = "message_root_finished"
    ACCESS_DENIED = "access_denied"
    OUTSIDER_ANSWERED = "outsider_answered"
    """Someone without access pressed a control and was sent a message of their own instead."""
    ACCESS_FAILED = "access_failed"
    GUARD_DENIED = "guard_denied"
    GUARD_FAILED = "guard_failed"
    CHALLENGE_ISSUED = "challenge_issued"
    """A guard asked the actor to reaffirm; nothing ran, and approval starts a fresh press."""
    CHALLENGE_DECLINED = "challenge_declined"
    """The actor answered a challenge with no, so the press it asked about never resumed."""
    MISSING = "missing"
    INVALID_SELECTION = "invalid_selection"
    STALE = "stale"
    """The press came from a message older than the state it would act on, so nothing ran.

    A press from a superseded render is only acknowledged. A press on a message that a
    failed edit left behind is answered by repainting the current state.
    """
    VALIDATION_RETRY = "validation_retry"
    COMPLETED = "completed"
    ACTION_FAILED = "action_failed"
    DELIVERY_FAILED = "delivery_failed"
    CANCELLED = "cancelled"


class ActionStatus(StrEnum):
    """How far an admitted portable action chain progressed."""

    NOT_RUN = "not_run"
    HANDLED = "handled"
    SHORT_CIRCUITED = "short_circuited"
    FAILED = "failed"
    CANCELLED = "cancelled"


class PresentationStatus(StrEnum):
    """How the presentation required by an operation settled."""

    NOT_REQUIRED = "not_required"
    ACKNOWLEDGED = "acknowledged"
    NO_CHANGE = "no_change"
    UNCHANGED = "unchanged"
    """A dirty render was staged and found identical to the one on screen, so nothing was written."""
    WRITTEN = "written"
    ABANDONED = "abandoned"
    FAILED = "failed"
    SUPERSEDED = "superseded"


@dataclass(frozen=True, slots=True)
class GenerationDecision:
    """Submitted and admitted render generations for one dispatch."""

    submitted: int | None
    active: int
    rebased: bool = False


@dataclass(frozen=True, slots=True)
class DispatchResult:
    """Keep handler success distinct from delivery and admission outcomes.

    For example, a handler can finish successfully while delivery of its new display
    fails. disposition describes the overall dispatch; action and presentation retain
    those separate outcomes, and generation records which display the press targeted.
    """

    disposition: DispatchDisposition
    action: ActionStatus
    presentation: PresentationStatus
    generation: GenerationDecision


type AttributeValue = str | int | float | bool | None


@dataclass(frozen=True, slots=True)
class TraceId:
    """A W3C-compatible 128-bit trace identifier."""

    value: bytes

    def __post_init__(self) -> None:
        if len(self.value) != 16 or not any(self.value):
            message = "trace IDs must contain 16 bytes and cannot be all zero"
            raise ValueError(message)

    @override
    def __str__(self) -> str:
        return self.value.hex()


@dataclass(frozen=True, slots=True)
class SpanId:
    """A W3C-compatible 64-bit span identifier."""

    value: bytes

    def __post_init__(self) -> None:
        if len(self.value) != 8 or not any(self.value):
            message = "span IDs must contain 8 bytes and cannot be all zero"
            raise ValueError(message)

    @override
    def __str__(self) -> str:
        return self.value.hex()


# The Pydantic snapshot export uses the readable W3C IDs and ISO timestamps that
# diagnostic consumers already receive, rather than exposing dataclass byte fields.
type _TraceIdJson = Annotated[TraceId, PlainSerializer(str, return_type=str)]
type _SpanIdJson = Annotated[SpanId, PlainSerializer(str, return_type=str)]
type _OptionalSpanIdJson = Annotated[
    SpanId | None, PlainSerializer(lambda value: None if value is None else str(value), return_type=str | None)
]
type _TimestampJson = Annotated[datetime, PlainSerializer(lambda value: value.isoformat(), return_type=str)]


@dataclass(frozen=True, slots=True)
class TraceLink:
    """A causal edge to work outside the current trace tree."""

    trace_id: _TraceIdJson
    span_id: _SpanIdJson


@dataclass(frozen=True, slots=True)
class SpanAttribute:
    """One bounded scalar attached to a retained span."""

    key: str
    value: AttributeValue


@dataclass(frozen=True, slots=True)
class TraceResult:
    """Framework-independent operation result and optional bounded detail."""

    status: TraceStatus
    detail: str | None = None
    dispatch: DispatchResult | None = None
    presentation: PresentationStatus | None = None


@dataclass(frozen=True, slots=True)
class RuntimeSpan:
    """A finished interval; started is seconds from its trace start and duration is elapsed seconds."""

    span_id: _SpanIdJson
    parent_span_id: _OptionalSpanIdJson
    name: str
    started: float
    duration: float
    status: TraceStatus
    attributes: tuple[SpanAttribute, ...] = ()
    links: tuple[TraceLink, ...] = ()
    omitted_links: int = 0


@dataclass(frozen=True, slots=True)
class RuntimeTrace:
    """A completed operation; started is seconds from profiler startup and spans are parent-linked."""

    trace_id: _TraceIdJson
    root_span_id: _SpanIdJson
    operation: OperationKind
    name: str
    started: float
    duration: float
    result: TraceResult
    spans: tuple[RuntimeSpan, ...]
    links: tuple[TraceLink, ...] = ()
    omitted_links: int = 0
    deadline_missed: bool = False
    counters: tuple[TraceCounter, ...] = ()


@dataclass(frozen=True, slots=True)
class ActiveSpanSnapshot:
    """An unfinished span with start offset from its trace and elapsed duration, both in seconds."""

    span_id: _SpanIdJson
    parent_span_id: _OptionalSpanIdJson
    name: str
    started: float
    elapsed: float


@dataclass(frozen=True, slots=True)
class ActiveTraceSnapshot:
    """An unfinished operation with start offset from profiler startup and elapsed seconds."""

    trace_id: _TraceIdJson
    operation: OperationKind
    name: str
    started: float
    elapsed: float
    current_spans: tuple[ActiveSpanSnapshot, ...]


@dataclass(frozen=True, slots=True)
class HistogramSnapshot:
    """Count durations in fixed buckets, using seconds for bounds and measured values.

    Each count covers values above the previous bound and at or below its own bound;
    the final count covers values above every bound. Counts are not cumulative.
    """

    bounds: tuple[float, ...]
    counts: tuple[int, ...]
    observations: int
    total: float
    minimum: float | None
    maximum: float | None

    def percentile(self, fraction: float) -> float | None:
        """Estimate the quantile using its bucket's upper bound, or None without observations.

        Fraction must be in [0, 1]. The overflow bucket returns the observed maximum rather
        than an infinite bound; other buckets return their configured upper bound.
        """
        if not 0 <= fraction <= 1:
            message = "percentile fraction must be between zero and one"
            raise ValueError(message)
        if self.observations == 0:
            return None
        rank = max(1, math.ceil(fraction * self.observations))
        seen = 0
        for index, count in enumerate(self.counts):
            seen += count
            if seen >= rank:
                return self.maximum if index == len(self.bounds) else self.bounds[index]
        return self.maximum


@dataclass(frozen=True, slots=True)
class AggregateKey:
    """Bounded low-cardinality identity for an operation aggregate."""

    operation: OperationKind | None
    name: str
    status: TraceStatus | None
    detail: str | None
    disposition: DispatchDisposition | None
    action: ActionStatus | None
    presentation: PresentationStatus | None


@dataclass(frozen=True, slots=True)
class OperationAggregate:
    """Lifetime and recent-window latency for one aggregate key."""

    key: AggregateKey
    lifetime: HistogramSnapshot
    window: HistogramSnapshot


@dataclass(frozen=True, slots=True)
class SpanAggregateKey:
    """Bounded low-cardinality identity for a span aggregate."""

    operation: OperationKind | None
    operation_name: str
    span_name: str
    status: TraceStatus | None


@dataclass(frozen=True, slots=True)
class SpanAggregate:
    """Lifetime and recent-window latency for one span key."""

    key: SpanAggregateKey
    lifetime: HistogramSnapshot
    window: HistogramSnapshot


@dataclass(frozen=True, slots=True)
class TraceCounter:
    """One bounded counter contribution retained with a completed trace."""

    name: str
    value: int


@dataclass(frozen=True, slots=True)
class CounterAggregateKey:
    """Bounded low-cardinality identity for an operation counter."""

    operation: OperationKind | None
    operation_name: str
    counter_name: str


@dataclass(frozen=True, slots=True)
class CounterAggregate:
    """Lifetime and rolling-window sums for one operation counter."""

    key: CounterAggregateKey
    lifetime: int
    window: int


@dataclass(frozen=True, slots=True)
class ProfilerHealth:
    """Bounds and loss counters that make the profiler's own behavior visible."""

    active: int
    retained_recent: int
    retained_slow: int
    retained_failed: int
    retained_deadline_misses: int
    sampled_out: int
    dropped_traces: int
    evicted: int
    rejected_attributes: int
    internal_failures: int


@dataclass(frozen=True, slots=True)
class RuntimeSnapshot:
    """One immutable diagnostic view of an in-process profiler."""

    schema_version: int
    process_id: str
    started_at: _TimestampJson
    captured_at: _TimestampJson
    uptime: float
    window_seconds: float
    active: tuple[ActiveTraceSnapshot, ...]
    recent: tuple[RuntimeTrace, ...]
    slow: tuple[RuntimeTrace, ...]
    failed: tuple[RuntimeTrace, ...]
    deadline_misses: tuple[RuntimeTrace, ...]
    aggregates: tuple[OperationAggregate, ...]
    span_aggregates: tuple[SpanAggregate, ...]
    counter_aggregates: tuple[CounterAggregate, ...]
    health: ProfilerHealth


_SNAPSHOT_WIRE = TypeAdapter(RuntimeSnapshot)


def snapshot_json(snapshot: RuntimeSnapshot, *, indent: int | None = None) -> str:
    """Serialize a runtime snapshot without consulting live profiler state."""
    if not isinstance(snapshot, RuntimeSnapshot):
        message = "snapshot must be a RuntimeSnapshot"
        raise TypeError(message)
    separators = None if indent is not None else (",", ":")
    return json.dumps(_SNAPSHOT_WIRE.dump_python(snapshot, mode="json"), indent=indent, separators=separators)
