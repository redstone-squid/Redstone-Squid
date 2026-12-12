"""Runtime span parentage, retention bounds, aggregates, and failure isolation."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from squid_ui import testing
from squid_ui.profiling import (
    MemoryProfiler,
    OperationKind,
    OperationRecorder,
    TraceResult,
    TraceStatus,
)


def _clock() -> testing.ManualClock:
    """The profiler's clock, seeded where this file's expected timestamps assume it starts."""
    return testing.ManualClock(monotonic=100.0, wall=datetime(2026, 8, 22, tzinfo=UTC))


def _ids() -> Iterator[bytes]:
    counter = 1
    while True:
        yield counter.to_bytes(16, "big")
        counter += 1


def profiler(clock: testing.ManualClock, **kwargs: object) -> MemoryProfiler:
    generated = _ids()

    def next_id(size: int) -> bytes:
        return next(generated)[-size:]

    return MemoryProfiler(
        clock=clock.monotonic,
        wall_clock=clock.utc,
        id_source=next_id,
        **cast(Any, kwargs),
    )


def only_trace(subject: MemoryProfiler):
    traces = (
        subject.snapshot().recent
        + subject.snapshot().slow
        + subject.snapshot().failed
        + subject.snapshot().deadline_misses
    )
    assert len(traces) == 1
    return traces[0]


def aggregate(subject: MemoryProfiler, name: str):
    for item in subject.snapshot().aggregates:
        if item.key.name == name:
            return item
    raise AssertionError(f"missing aggregate {name}")


def span_aggregate(subject: MemoryProfiler, name: str):
    for item in subject.snapshot().span_aggregates:
        if item.key.span_name == name:
            return item
    raise AssertionError(f"missing span aggregate {name}")


def test_concurrent_sibling_spans_keep_operation_parent() -> None:
    clock = _clock()
    subject = profiler(clock)

    entered = asyncio.Event()
    release = asyncio.Event()

    async def child(operation: OperationRecorder, name: str) -> None:
        with operation.span(name):
            entered.set()
            await release.wait()

    async def run() -> None:
        with subject.operation(OperationKind.DELIVERY, name="notify") as operation:
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(child(operation, "one"))
                tasks.create_task(child(operation, "two"))
                await entered.wait()
                clock.advance(1.0)
                release.set()

    asyncio.run(run())

    root, one, two = only_trace(subject).spans
    assert one.parent_span_id == root.span_id
    assert two.parent_span_id == root.span_id


def test_escaping_exception_records_only_type() -> None:
    clock = _clock()
    subject = profiler(clock)

    with pytest.raises(LookupError), subject.operation(OperationKind.DELIVERY, name="lookup"):
        raise LookupError("secret payload")

    trace = subject.snapshot().failed[0]
    assert trace.result == TraceResult(TraceStatus.FAILED, "builtins.LookupError")
    detail = trace.result.detail
    assert detail is not None
    assert "secret payload" not in detail


def test_cancellation_is_recorded_and_propagated() -> None:
    clock = _clock()
    subject = profiler(clock)

    async def cancelled() -> None:
        with subject.operation(OperationKind.REFRESH, name="refresh"):
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(cancelled())

    assert subject.snapshot().failed[0].result.status is TraceStatus.CANCELLED


def test_tail_sampling_prefers_fail_slow_and_deadline() -> None:
    clock = _clock()
    calls: list[int] = []

    def sample_source() -> float:
        calls.append(1)
        return 0.0

    subject = profiler(
        clock,
        recent=1,
        slow=1,
        failed=1,
        deadline_misses=1,
        slow_threshold=1.0,
        sample_source=sample_source,
    )

    with subject.operation(OperationKind.DISPATCH, name="ok"):
        clock.advance(0.1)
    with subject.operation(OperationKind.DISPATCH, name="slow"):
        clock.advance(2.0)
    with pytest.raises(RuntimeError), subject.operation(OperationKind.DISPATCH, name="fail"):
        raise RuntimeError
    with subject.operation(OperationKind.REFRESH, name="miss") as operation:
        operation.mark_deadline_missed()
        clock.advance(0.1)

    snapshot = subject.snapshot()
    assert [trace.name for trace in snapshot.recent] == ["ok"]
    assert [trace.name for trace in snapshot.slow] == ["slow"]
    assert [trace.name for trace in snapshot.failed] == ["fail"]
    assert [trace.name for trace in snapshot.deadline_misses] == ["miss"]
    assert snapshot.health.sampled_out == 0
    assert calls == []


def test_all_operations_contribute_to_aggregates() -> None:
    clock = _clock()
    subject = profiler(clock, recent=0, slow=0, failed=0, deadline_misses=0)

    with subject.operation(OperationKind.DISPATCH, name="first") as operation, operation.span("handler"):
        clock.advance(0.1)
    with subject.operation(OperationKind.DISPATCH, name="second"):
        clock.advance(0.1)
    with subject.operation(OperationKind.DISPATCH, name="third"):
        clock.advance(0.1)

    assert subject.snapshot().recent == ()
    assert subject.snapshot().health.sampled_out == 0
    assert subject.snapshot().health.dropped_traces == 3
    assert aggregate(subject, "first").lifetime.observations == 1
    assert span_aggregate(subject, "handler").lifetime.observations == 1
    assert sum(item.lifetime.observations for item in subject.snapshot().aggregates) == 3


def test_rolling_window_histograms_expire_without_new_traces() -> None:
    clock = _clock()
    subject = profiler(clock, window_seconds=10, window_slices=2)

    with subject.operation(OperationKind.SEND, name="send") as operation, operation.span("write"):
        clock.advance(0.5)

    assert aggregate(subject, "send").window.observations == 1
    assert span_aggregate(subject, "write").window.observations == 1
    clock.advance(11)
    assert aggregate(subject, "send").window.observations == 0
    assert span_aggregate(subject, "write").window.observations == 0


def test_profiler_failure_isolation_preserves_application_behavior() -> None:
    clock = _clock()

    def bad_ids(_: int) -> bytes:
        return b"\x00" * 16

    subject = MemoryProfiler(clock=clock.monotonic, wall_clock=clock.utc, id_source=bad_ids)

    with subject.operation(OperationKind.DISPATCH, name="bad"):
        pass

    snapshot = subject.snapshot()
    assert snapshot.active == ()
    assert snapshot.health.internal_failures >= 1
