"""Bounded, task-local traces of dependency validation and computed evaluation."""

from collections import deque
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from squid_reactivity._addresses import CellAddress

if TYPE_CHECKING:
    from squid_reactivity._tracking import _ReactiveSource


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
    outcome: Literal["hit", "changed", "equal", "failed", "pending"]
    duration_ns: int | None = None


@dataclass(frozen=True, slots=True)
class ListenerDecision:
    """Whether a queued listener should run after validating its last observation."""

    identity: int
    name: str
    observation_id: int | None
    run: bool


class Trace:
    """A rolling record of local events. Identities match model inspection reports."""

    def __init__(self, limit: int) -> None:
        self._events: deque[Invalidation | Computation | ListenerDecision] = deque(maxlen=limit)
        self._active = True

    @property
    def events(self) -> tuple[Invalidation | Computation | ListenerDecision, ...]:
        return tuple(self._events)

    def _invalidate(self, target: object, name: str, source: _ReactiveSource, expected: int, actual: int) -> None:
        address = source.address
        if isinstance(address, CellAddress):
            label = f"{type(address.owner).__name__}.{address.name}"
        elif address is None:
            label = getattr(source, "_label", type(source).__name__)
        else:
            label = type(address).__name__
        self._events.append(Invalidation(id(target), name, id(source), label, expected, actual))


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
