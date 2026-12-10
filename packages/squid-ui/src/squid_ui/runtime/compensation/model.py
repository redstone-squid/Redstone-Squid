"""External undo requests, attempts and their durable outcomes."""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum

from squid_reactivity.diagnostics import OperationEventSnapshot, emit_causal_event, has_event_observers
from squid_reactivity.operations import OperationContext
from squid_reactivity.transactions import (
    ExceptionReport,
    TransactionCommit,
    TransactionContext,
    TransactionPurpose,
    TransactionRelation,
)


@dataclass(frozen=True, slots=True)
class CompensationRetryPolicy:
    """Explicit retry limit for separately requested compensation executions."""

    max_attempts: int | None = None

    def __post_init__(self) -> None:
        if self.max_attempts is not None and self.max_attempts < 1:
            message = "compensation max_attempts must be positive or None"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class CompensationSpec:
    """Describe external undo work that can be retried with the same idempotency key.

    The application operation must make repeated calls safe. Retry limits count explicit
    undo attempts; the history does not run an automatic retry loop.
    """

    operation: Callable[[str], Awaitable[None]]
    idempotency_key: Callable[[TransactionCommit], str]
    retry: CompensationRetryPolicy = field(default_factory=CompensationRetryPolicy)


class CompensationStatus(Enum):
    """Progress of external undo work and the state undo that follows it."""

    REVERTING = "reverting"
    EXTERNAL_SUCCEEDED = "external_succeeded"
    REVERTED = "reverted"
    FAILED = "failed"
    CANCELLED = "cancelled"
    CONFLICT = "conflict"
    NEEDS_RECONCILIATION = "needs_reconciliation"


@dataclass(slots=True)
class CompensationExecution:
    """One compensation attempt. Reaching a terminal status ends the execution."""

    context: OperationContext
    idempotency_key: str
    status: CompensationStatus = CompensationStatus.REVERTING
    error: Exception | None = None

    @property
    def execution_id(self) -> uuid.UUID:
        return self.context.execution_id

    def transition(self, status: CompensationStatus, error: Exception | None = None) -> None:
        """Record an inspectable transition without changing any transactional domain state."""
        self.status = status
        self.error = error
        if not has_event_observers():
            return
        report = None if error is None else ExceptionReport.capture(error)
        emit_causal_event(
            OperationEventSnapshot(
                str(self.context.execution_id),
                None if self.context.root_transaction_id is None else str(self.context.root_transaction_id),
                self.context.cause,
                self.context.name,
                status.value,
                datetime.now(UTC),
                report,
            )
        )


@dataclass(frozen=True, slots=True)
class CompensationIntent:
    """Record which transaction needs external undo work and the key used to deduplicate it."""

    context: OperationContext
    original_transaction_id: uuid.UUID
    idempotency_key: str
    started_at: datetime

    def transaction_context(self, name: str) -> TransactionContext:
        """Link an intent or reversal transaction to this compensation attempt."""
        return TransactionContext.create(
            name,
            kind=TransactionPurpose.COMPENSATION,
            cause=self.context.causal_ref(),
            root_transaction_id=self.context.root_transaction_id,
            relation=TransactionRelation("compensates", self.original_transaction_id),
        )


@dataclass(frozen=True, slots=True)
class CompensationRecord:
    """The latest saved outcome and attempt count for external undo work."""

    intent: CompensationIntent
    status: CompensationStatus
    attempts: int
    updated_at: datetime
    error: ExceptionReport | None = None


@dataclass(frozen=True, slots=True)
class CompensationClaim:
    """An outbox decision to dispatch or skip an already completed external effect."""

    dispatch: bool
    attempts: int
    status: CompensationStatus
