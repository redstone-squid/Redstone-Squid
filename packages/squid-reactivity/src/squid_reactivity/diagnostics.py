"""Observe reactive work through redacted snapshots and scoped sinks.

Transaction results retain live change tokens for in-process history. Diagnostic
snapshots carry counts and causal identities instead, so sinks can retain them
without keeping reactive owners alive. Observer scopes apply redaction before
passing snapshots to a sink; applications own storage and serialization.
"""

import logging
import uuid
from collections import deque
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from contextvars import Context, ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, override

from squid_reactivity._snapshots import (
    DEFAULT_REDACTION,
    CausalEventSnapshot,
    ContinuationFailureSnapshot,
    OperationEventSnapshot,
    PreconditionSnapshot,
    RedactionPolicy,
    ResourceEventSnapshot,
    TransactionResultSnapshot,
    Validation,
)
from squid_reactivity.transactions._context import CausalRef, ExceptionReport
from squid_reactivity.transactions._results import TransactionCommit, TransactionResult, TransactionRollback

__all__ = [
    "DEFAULT_REDACTION",
    "CausalEventSnapshot",
    "ContinuationFailureSnapshot",
    "EventLedger",
    "EventSink",
    "OperationEventSnapshot",
    "PreconditionSnapshot",
    "RedactionPolicy",
    "ResourceEventSnapshot",
    "TransactionResultSnapshot",
    "Validation",
    "copy_event_observers",
    "emit_causal_event",
    "emit_continuation_failure",
    "has_event_observers",
    "observe_events",
]


_log = logging.getLogger(__name__)


class EventSink(Protocol):
    """Accept diagnostic snapshots synchronously without retaining live reactive objects."""

    __slots__ = ()

    def accept(self, event: CausalEventSnapshot, /) -> None: ...


class EventLedger(EventSink):
    """Keep the most recent diagnostic events, up to the configured limit.

    Pass this ledger to observe_events to collect events within an execution scope.
    """

    def __init__(self, limit: int = 100) -> None:
        if limit < 1:
            message = "an event ledger needs room for at least one event"
            raise ValueError(message)
        self._events: deque[CausalEventSnapshot] = deque(maxlen=limit)

    @property
    def events(self) -> tuple[CausalEventSnapshot, ...]:
        return tuple(self._events)

    @property
    def results(self) -> tuple[TransactionResultSnapshot, ...]:
        return tuple(event for event in self._events if isinstance(event, TransactionResultSnapshot))

    @override
    def accept(self, result: CausalEventSnapshot) -> None:
        self._events.append(result)


@dataclass(slots=True)
class _Observer:
    sink: EventSink | None
    redaction: RedactionPolicy
    include_validation: bool


_EVENT_OBSERVERS: ContextVar[tuple[_Observer, ...]] = ContextVar("squid_reactivity_observers", default=())
"""Diagnostic registrations for this scope, inherited by spawned tasks.

Each registration is disabled when its owning scope exits, including in child contexts.
Schedulers copying registrations into background work preserve that lifetime, not just the sink.
"""


@contextmanager
def observe_events(
    sink: EventSink,
    *,
    redaction: RedactionPolicy = DEFAULT_REDACTION,
    include_validation: bool = False,
) -> Generator[EventSink]:
    """Observe work in this execution scope and tasks started within it.

    Exiting disables delivery even in child tasks that inherited the scope. The
    scope owns the registration, not the sink. Nested scopes for the same sink
    deliver once using the innermost active scope's options. Set include_validation
    to attach the checked cell versions to each transaction result.
    """
    registration = _Observer(sink, redaction, include_validation)
    with _EVENT_OBSERVERS.set((*_EVENT_OBSERVERS.get(), registration)):
        try:
            yield sink
        finally:
            registration.sink = None


def copy_event_observers(base: Context) -> Context:
    """Add current diagnostic registrations to a copy of another execution context.

    Schedulers can use this when starting work with a clean context. Registrations
    still expire when their original observation scopes exit.
    """
    context = base.copy()
    inherited = context.get(_EVENT_OBSERVERS, ())
    registrations = {id(observer): observer for observer in (*inherited, *_EVENT_OBSERVERS.get())}
    context.run(_EVENT_OBSERVERS.set, tuple(registrations.values()))
    return context


def has_event_observers() -> bool:
    """Whether this execution scope has any active diagnostic observers."""
    for observer in _EVENT_OBSERVERS.get():  # noqa: SIM110 - Avoid allocating a generator for each event.
        if observer.sink is not None:
            return True
    return False


def _active_observers(observers: tuple[_Observer, ...]) -> Iterator[tuple[EventSink, _Observer]]:
    """Use the innermost active registration for each sink, even in copied contexts."""
    seen: set[int] = set()
    for observer in reversed(observers):
        sink = observer.sink
        if sink is not None and id(sink) not in seen:
            seen.add(id(sink))
            yield sink, observer


def has_validation_observers() -> bool:
    """Whether a sink has opted into transaction validation details."""
    observers = _EVENT_OBSERVERS.get()
    return bool(observers) and any(observer.include_validation for _, observer in _active_observers(observers))


def emit_causal_event(event: TransactionResult | CausalEventSnapshot, *, validation: Validation | None = None) -> None:
    """Deliver an event under each observer's redaction policy, isolating sink failures.

    A transaction result is summarised first, and a sink that fails on one is reported
    as a continuation failure of that transaction.
    """
    observers = _EVENT_OBSERVERS.get()
    if not observers:
        return
    if isinstance(event, TransactionResultSnapshot):
        validation = event.validation
    snapshots: dict[tuple[RedactionPolicy, bool], CausalEventSnapshot] = {}
    failures: list[tuple[str, Exception]] = []
    for sink, observer in _active_observers(observers):
        try:
            key = (observer.redaction, observer.include_validation)
            snapshot = snapshots.get(key)
            if snapshot is None:
                details = validation if observer.include_validation else None
                snapshot = snapshots[key] = observer.redaction._snapshot(event, details)
            sink.accept(snapshot)
        except Exception as error:
            _log.exception("a diagnostic event sink failed")
            failures.append((type(sink).__qualname__, error))
    # Only transaction-result delivery generates failure events. A failed delivery of
    # those diagnostics is logged without producing another diagnostic recursively.
    if isinstance(event, (TransactionCommit, TransactionRollback)):
        for callback, error in failures:
            emit_continuation_failure(event, "result_sink", callback, error)


def emit_async_event(
    event_type: type[OperationEventSnapshot] | type[ResourceEventSnapshot],
    identity: uuid.UUID,
    cause: CausalRef | None,
    root_transaction_id: uuid.UUID | None,
    name: str,
    status: str,
    error: BaseException | None,
) -> None:
    if has_event_observers():
        emit_causal_event(
            event_type(
                str(identity),
                None if root_transaction_id is None else str(root_transaction_id),
                cause,
                name,
                status,
                datetime.now(UTC),
                None if error is None else ExceptionReport.capture(error),
            )
        )


def emit_continuation_failure(result: TransactionResult, stage: str, callback: str, error: BaseException) -> None:
    """Report a callback failure linked to its transaction outcome."""
    if not has_event_observers():
        return
    emit_causal_event(
        ContinuationFailureSnapshot(
            str(uuid.uuid7()),
            str(result.context.root_transaction_id),
            result.context.causal_ref(),
            stage,
            callback,
            datetime.now(UTC),
            ExceptionReport.capture(error),
        )
    )
