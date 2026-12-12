"""Bound lifetime and rolling statistics independently of trace sampling."""

import math
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from functools import partial
from typing import Self

from squid_ui.profiling.model import (
    AggregateKey,
    CounterAggregate,
    CounterAggregateKey,
    HistogramSnapshot,
    OperationAggregate,
    SpanAggregate,
    SpanAggregateKey,
)
from squid_ui.profiling.scopes import MutableTrace

_OVERFLOW = "<overflow>"
_OPERATION_OVERFLOW = AggregateKey(None, _OVERFLOW, None, None, None, None, None)
_SPAN_OVERFLOW = SpanAggregateKey(None, _OVERFLOW, _OVERFLOW, None)
_COUNTER_OVERFLOW = CounterAggregateKey(None, _OVERFLOW, _OVERFLOW)


@dataclass(slots=True)
class _Histogram:
    bounds: tuple[float, ...]
    counts: list[int]
    observations: int = 0
    total: float = 0.0
    minimum: float | None = None
    maximum: float | None = None

    @classmethod
    def empty(cls, bounds: tuple[float, ...]) -> Self:
        return cls(bounds, [0] * (len(bounds) + 1))

    def observe(self, value: float) -> None:
        index = len(self.bounds)
        for candidate, bound in enumerate(self.bounds):
            if value <= bound:
                index = candidate
                break
        self.counts[index] += 1
        self.observations += 1
        self.total += value
        self.minimum = value if self.minimum is None else min(self.minimum, value)
        self.maximum = value if self.maximum is None else max(self.maximum, value)

    def merge(self, other: _Histogram) -> None:
        self.counts = [left + right for left, right in zip(self.counts, other.counts, strict=True)]
        self.observations += other.observations
        self.total += other.total
        if other.minimum is not None:
            self.minimum = other.minimum if self.minimum is None else min(self.minimum, other.minimum)
        if other.maximum is not None:
            self.maximum = other.maximum if self.maximum is None else max(self.maximum, other.maximum)

    def freeze(self) -> HistogramSnapshot:
        return HistogramSnapshot(
            self.bounds,
            tuple(self.counts),
            self.observations,
            self.total,
            self.minimum,
            self.maximum,
        )


class _Aggregates:
    """Operation durations, span durations, and counters observed over one interval."""

    def __init__(self, bounds: tuple[float, ...]) -> None:
        empty = partial(_Histogram.empty, bounds)
        self.operations: defaultdict[AggregateKey, _Histogram] = defaultdict(empty)
        self.spans: defaultdict[SpanAggregateKey, _Histogram] = defaultdict(empty)
        self.counters: Counter[CounterAggregateKey] = Counter()

    def merge(self, other: _Aggregates) -> None:
        for key, histogram in other.operations.items():
            self.operations[key].merge(histogram)
        for span_key, histogram in other.spans.items():
            self.spans[span_key].merge(histogram)
        self.counters.update(other.counters)


@dataclass(slots=True)
class _WindowSlice:
    index: int
    totals: _Aggregates


class AggregateStore:
    """Collect every closed trace, keeping one overflow bucket per key space."""

    def __init__(
        self,
        *,
        bounds: tuple[float, ...],
        window_seconds: float,
        window_slices: int,
        max_aggregate_keys: int,
        max_span_aggregate_keys: int,
        max_counter_keys: int,
    ) -> None:
        self._bounds = bounds
        self.window_seconds = window_seconds
        self._window_slices = window_slices
        self._slice_seconds = window_seconds / window_slices
        self._max_aggregate_keys = max_aggregate_keys
        self._max_span_aggregate_keys = max_span_aggregate_keys
        self._max_counter_keys = max_counter_keys
        self._window: deque[_WindowSlice] = deque(maxlen=window_slices)
        self._lifetime = _Aggregates(bounds)

    def clear(self) -> None:
        self._lifetime = _Aggregates(self._bounds)
        self._window.clear()

    def snapshot(
        self, now: float
    ) -> tuple[tuple[OperationAggregate, ...], tuple[SpanAggregate, ...], tuple[CounterAggregate, ...]]:
        self._trim_window(math.floor(now / self._slice_seconds))
        window = _Aggregates(self._bounds)
        for window_slice in self._window:
            window.merge(window_slice.totals)
        aggregates = tuple(
            OperationAggregate(
                key,
                histogram.freeze(),
                window.operations[key].freeze(),
            )
            for key, histogram in self._lifetime.operations.items()
        )
        span_aggregates = tuple(
            SpanAggregate(
                key,
                histogram.freeze(),
                window.spans[key].freeze(),
            )
            for key, histogram in self._lifetime.spans.items()
        )
        counter_aggregates = tuple(
            CounterAggregate(key, value, window.counters[key]) for key, value in self._lifetime.counters.items()
        )
        return aggregates, span_aggregates, counter_aggregates

    def record(self, trace: MutableTrace, ended: float) -> None:
        assert trace.result is not None
        dispatch = trace.result.dispatch
        key = AggregateKey(
            trace.operation,
            trace.name,
            trace.result.status,
            trace.result.detail,
            None if dispatch is None else dispatch.disposition,
            None if dispatch is None else dispatch.action,
            trace.result.presentation if dispatch is None else dispatch.presentation,
        )
        if key not in self._lifetime.operations and len(self._lifetime.operations) >= self._max_aggregate_keys:
            key = _OPERATION_OVERFLOW
        duration = trace.duration
        self._lifetime.operations[key].observe(duration)

        slice_index = math.floor(ended / self._slice_seconds)
        if not self._window or self._window[-1].index != slice_index:
            self._window.append(_WindowSlice(slice_index, _Aggregates(self._bounds)))
        current = self._window[-1].totals
        current.operations[key].observe(duration)
        for span in trace.spans.values():
            if span.span_id == trace.root_span_id:
                continue
            span_key = SpanAggregateKey(trace.operation, trace.name, span.name, span.status)
            if span_key not in self._lifetime.spans and len(self._lifetime.spans) >= self._max_span_aggregate_keys:
                span_key = _SPAN_OVERFLOW
            duration = span.duration
            self._lifetime.spans[span_key].observe(duration)
            current.spans[span_key].observe(duration)
        for name, value in trace.counters.items():
            counter_key = CounterAggregateKey(trace.operation, trace.name, name)
            if counter_key not in self._lifetime.counters and len(self._lifetime.counters) >= self._max_counter_keys:
                counter_key = _COUNTER_OVERFLOW
            self._lifetime.counters[counter_key] += value
            current.counters[counter_key] += value
        self._trim_window(slice_index)

    def _trim_window(self, current_index: int) -> None:
        earliest = current_index - self._window_slices + 1
        while self._window and self._window[0].index < earliest:
            self._window.popleft()
