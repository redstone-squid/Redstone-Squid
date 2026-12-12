"""Observe reactive work through redacted snapshots and scoped sinks.

Transaction results retain live change tokens for in-process history. Diagnostic
snapshots carry counts and causal identities instead, so sinks can retain them
without keeping reactive owners alive. Observer scopes apply redaction before
passing snapshots to a sink; applications own storage and serialization.
"""

import logging
import uuid
from collections import deque
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import Context, ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal, Protocol, override

from squid_reactivity.transactions._context import (
    ActorRef,
    CausalRef,
    ExceptionReport,
    TransactionRelation,
)
from squid_reactivity.transactions._results import (
    ChangeReport,
    CommitSequence,
    ConflictDetail,
    TransactionCommit,
    TransactionResult,
    TransactionRollback,
)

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
    "TransactionValidationSnapshot",
    "copy_event_observers",
    "emit_causal_event",
    "emit_continuation_failure",
    "has_event_observers",
    "observe_events",
]


@dataclass(frozen=True, slots=True)
class TransactionResultSnapshot:
    """A transaction summary containing change counts instead of cell values."""

    transaction_id: str
    root_transaction_id: str
    cause: CausalRef | None
    kind: str
    name: str
    terminal: str
    timestamp: datetime
    sequence: CommitSequence | None
    reason: str | None
    changes: ChangeReport
    tags: frozenset[str] = frozenset()
    actor: ActorRef | None = None
    metadata: tuple[tuple[str, str], ...] = ()
    relation: TransactionRelation | None = None
    conflict: ConflictDetail | None = None
    exception: ExceptionReport | None = None

    @classmethod
    def from_result(
        cls,
        result: TransactionResult,
        policy: RedactionPolicy | None = None,
    ) -> TransactionResultSnapshot:
        policy = DEFAULT_REDACTION if policy is None else policy
        context = result.context
        if isinstance(result, TransactionCommit):
            terminal = "committed"
            timestamp = result.committed_at
            sequence = result.sequence
            reason = None
            changes = ChangeReport(len(result.patches), len(result.participant_changes))
            tags = result.tags
            conflict = None
            exception = None
        else:
            terminal = "rolled_back"
            timestamp = result.rolled_back_at
            sequence = None
            reason = result.reason.value
            changes = result.staged_report
            tags = frozenset()
            conflict = result.conflict
            exception = result.exception
        snapshot = cls(
            transaction_id=str(context.transaction_id),
            root_transaction_id=str(context.root_transaction_id),
            cause=context.cause,
            kind=context.kind.value,
            name=context.name,
            terminal=terminal,
            timestamp=timestamp,
            sequence=sequence,
            reason=reason,
            changes=changes,
            tags=tags,
            actor=context.actor,
            metadata=tuple(sorted(context.metadata.items())) if policy.include_metadata else (),
            relation=context.relation,
            conflict=conflict,
            exception=exception,
        )
        return policy.redact(snapshot)


@dataclass(frozen=True, slots=True)
class PreconditionSnapshot:
    """One effective version condition, without retaining its cell or value.

    Origin identifies the winning rule: explicit conditions override strong reads,
    which override ordinary reads of cells subsequently written.
    """

    target_id: str
    expected_version: int
    actual_version: int
    origin: Literal["read_write", "strong_read", "explicit"]


@dataclass(frozen=True, slots=True)
class TransactionValidationSnapshot:
    """Effective conditions sampled at validation, delivered after the outcome.

    An empty tuple means no cell version conditions applied. A body failure before
    validation produces no event. Participant-specific validation is not included.
    """

    transaction_id: str
    root_transaction_id: str
    cause: CausalRef | None
    timestamp: datetime
    preconditions: tuple[PreconditionSnapshot, ...]


@dataclass(frozen=True, slots=True)
class OperationEventSnapshot:
    """One start or terminal transition of a causally identified operation execution."""

    execution_id: str
    root_transaction_id: str | None
    cause: CausalRef | None
    name: str
    status: str
    timestamp: datetime
    exception: ExceptionReport | None = None


@dataclass(frozen=True, slots=True)
class ResourceEventSnapshot:
    """One start or terminal transition of a causally identified resource generation."""

    generation_id: str
    root_transaction_id: str | None
    cause: CausalRef | None
    name: str
    status: str
    timestamp: datetime
    exception: ExceptionReport | None = None


@dataclass(frozen=True, slots=True)
class ContinuationFailureSnapshot:
    """A post-result failure that cannot alter the immutable transaction result."""

    failure_id: str
    root_transaction_id: str
    cause: CausalRef
    stage: str
    callback: str
    timestamp: datetime
    exception: ExceptionReport


type CausalEventSnapshot = (
    TransactionResultSnapshot
    | TransactionValidationSnapshot
    | OperationEventSnapshot
    | ResourceEventSnapshot
    | ContinuationFailureSnapshot
)


@dataclass(frozen=True, slots=True)
class RedactionPolicy:
    """Explicit portable-result policy for metadata and exception messages."""

    include_actor: bool = True
    include_metadata: bool = False
    include_exception_messages: bool = False

    def redact[SnapshotT: CausalEventSnapshot](self, snapshot: SnapshotT) -> SnapshotT:
        """Restrict sensitive fields, reusing the immutable event when nothing changes."""
        if isinstance(snapshot, TransactionValidationSnapshot):
            return snapshot
        exception = self.redact_exception(snapshot.exception)
        if isinstance(snapshot, TransactionResultSnapshot):
            actor = snapshot.actor if self.include_actor else None
            metadata = snapshot.metadata if self.include_metadata else ()
            if actor is snapshot.actor and metadata is snapshot.metadata and exception is snapshot.exception:
                return snapshot
            return replace(
                snapshot,
                actor=actor,
                metadata=metadata,
                exception=exception,
            )
        if exception is snapshot.exception:
            return snapshot
        if isinstance(snapshot, ContinuationFailureSnapshot):
            assert exception is not None
            return replace(snapshot, exception=exception)
        return replace(snapshot, exception=exception)

    def redact_exception(self, report: ExceptionReport | None) -> ExceptionReport | None:
        if report is None or self.include_exception_messages or report.message == "[redacted]":
            return report
        return ExceptionReport(report.type_name, "[redacted]")


DEFAULT_REDACTION = RedactionPolicy()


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
    to receive effective cell preconditions sampled at commit-time validation.
    """
    registration = _Observer(sink, redaction, include_validation)
    token = _EVENT_OBSERVERS.set((*_EVENT_OBSERVERS.get(), registration))
    try:
        yield sink
    finally:
        registration.sink = None
        _EVENT_OBSERVERS.reset(token)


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


def has_validation_observers() -> bool:
    """Whether a sink has opted into transaction validation details."""
    observers = _EVENT_OBSERVERS.get()
    if not observers:
        return False
    seen: set[int] = set()
    for observer in reversed(observers):
        if observer.sink is None or id(observer.sink) in seen:
            continue
        seen.add(id(observer.sink))
        if observer.include_validation:
            return True
    return False


def emit_causal_event(event: TransactionResult | CausalEventSnapshot) -> None:
    """Deliver an event under each observer's redaction policy, isolating sink failures.

    A transaction result is summarised first, and a sink that fails on one is reported
    as a continuation failure of that transaction.
    """
    observers = _EVENT_OBSERVERS.get()
    if not observers:
        return
    seen: set[int] = set()
    snapshots: dict[RedactionPolicy, CausalEventSnapshot] = {}
    failures: list[tuple[str, Exception]] = []
    for observer in reversed(observers):
        sink = observer.sink
        if sink is None or id(sink) in seen:
            continue
        seen.add(id(sink))
        if isinstance(event, TransactionValidationSnapshot) and not observer.include_validation:
            continue
        try:
            snapshot = snapshots.get(observer.redaction)
            if snapshot is None:
                snapshot = (
                    TransactionResultSnapshot.from_result(event, observer.redaction)
                    if isinstance(event, (TransactionCommit, TransactionRollback))
                    else observer.redaction.redact(event)
                )
                snapshots[observer.redaction] = snapshot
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
