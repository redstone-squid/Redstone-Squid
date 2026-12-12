"""Build immutable, redacted diagnostic records without retaining live reactive owners."""

from collections.abc import Container, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from squid_reactivity.transactions._context import (
    ActorRef,
    CausalRef,
    ExceptionReport,
    TransactionContext,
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

if TYPE_CHECKING:
    from squid_reactivity._cells import _Cell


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

    @classmethod
    def _capture(
        cls,
        context: TransactionContext,
        required: Mapping[_Cell[Any], int],
        *,
        strong: Container[_Cell[Any]],
        explicit: Container[_Cell[Any]],
    ) -> TransactionValidationSnapshot:
        """Sample the engine's resolved checks before publication can change the versions."""
        return cls(
            str(context.transaction_id),
            str(context.root_transaction_id),
            context.cause,
            datetime.now(UTC),
            tuple(
                PreconditionSnapshot(
                    f"slot:{cell.identity}",
                    version,
                    cell.version,
                    "explicit" if cell in explicit else "strong_read" if cell in strong else "read_write",
                )
                for cell, version in required.items()
            ),
        )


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

    def _snapshot(self, event: TransactionResult | CausalEventSnapshot) -> CausalEventSnapshot:
        if isinstance(event, (TransactionCommit, TransactionRollback)):
            return TransactionResultSnapshot.from_result(event, self)
        return self.redact(event)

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
            return replace(snapshot, actor=actor, metadata=metadata, exception=exception)
        if exception is None or exception is snapshot.exception:
            return snapshot
        return replace(snapshot, exception=exception)

    def redact_exception(self, report: ExceptionReport | None) -> ExceptionReport | None:
        if report is None or self.include_exception_messages or report.message == "[redacted]":
            return report
        return ExceptionReport(report.type_name, "[redacted]")


DEFAULT_REDACTION = RedactionPolicy()
