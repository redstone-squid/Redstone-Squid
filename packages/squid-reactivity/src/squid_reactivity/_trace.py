"""Bounded, task-local traces of dependency validation and computed evaluation."""

from collections import deque
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from squid_reactivity._computed import _ComputedNode
    from squid_reactivity._tracking import Dependencies, _ReactiveSource
    from squid_reactivity.subscriptions import _QueuedConsumer

type _Outcome = Literal["hit", "changed", "equal", "failed", "pending"]


@dataclass(frozen=True, slots=True)
class Invalidation:
    """The first changed input found while validating a cached result."""

    identity: int
    name: str
    source_id: int
    source_name: str
    expected_version: int
    actual_version: int


@dataclass(frozen=True, slots=True)
class Computation:
    """One synchronous computed access, with body time when evaluated."""

    identity: int
    name: str
    outcome: _Outcome
    duration_ns: int | None = None


@dataclass(frozen=True, slots=True)
class ListenerDecision:
    """Whether a queued listener should run after validating its last observation."""

    identity: int
    name: str
    observation_id: int | None
    run: bool


type _TraceEvent = Invalidation | Computation | ListenerDecision


class Trace:
    """A rolling record of local events. Identities match model inspection reports."""

    def __init__(self, limit: int) -> None:
        self._events: deque[_TraceEvent] = deque(maxlen=limit)
        self._active = True

    @property
    def events(self) -> tuple[_TraceEvent, ...]:
        return tuple(self._events)

    def _invalidate(self, target: object, name: str, source: _ReactiveSource, expected: int, actual: int) -> None:
        address = source.address
        label = address._trace_label if address is not None else getattr(source, "_label", type(source).__name__)
        self._events.append(Invalidation(id(target), name, id(source), label, expected, actual))

    def _computation(self, node: _ComputedNode, outcome: _Outcome, duration_ns: int | None = None) -> None:
        self._events.append(Computation(id(node), node._label, outcome, duration_ns))

    def _listener(self, listener: _QueuedConsumer, previous: Dependencies | None, *, run: bool) -> None:
        observation = id(previous) if previous is not None else None
        self._events.append(ListenerDecision(id(listener), listener.describe(), observation, run))


_TRACE: ContextVar[Trace | None] = ContextVar("squid_reactivity_trace", default=None)


def _recording() -> Trace | None:
    recording = _TRACE.get()
    return recording if recording is not None and recording._active else None


@contextmanager
def trace(*, limit: int = 100) -> Generator[Trace]:
    """Record the innermost scope's events until exit, including inherited tasks."""
    if limit < 1:
        message = "a trace needs room for at least one event"
        raise ValueError(message)
    recording = Trace(limit)
    with _TRACE.set(recording):
        try:
            yield recording
        finally:
            recording._active = False
