"""Undo and redo committed UI actions, including explicit undo work outside the UI.

History records the state changes made by a successful action. Undo applies their
inverse changes in a new action; it does not rerun the original handler. By default,
version checks reject an undo that would overwrite a later change to the same state.

Use a ReversibleOperation for an application edit with its own inverse.
"""

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from types import TracebackType
from typing import Any, Literal, Protocol, Self, overload

from squid_reactivity import ReactiveConflictError, ReactiveWriteError, Signal
from squid_reactivity.transactions import (
    ConflictDetail,
    FrameworkIntegrityError,
    FreshTransactionError,
    HistoryLease,
    Origin,
    RetainsHistory,
    ReversalPlan,
    ReversalResult,
    Transaction,
    TransactionCommit,
    TransactionContext,
    TransactionId,
    TransactionPurpose,
    TransactionRelation,
    TransactionView,
    current_transaction,
    enlist,
    fresh_transaction,
    strong_read,
)
from squid_ui.content.text import TextLike, capture_label, source_text
from squid_ui.errors import SquidUiError


class HistoryRecorder(Protocol):
    """Reserve one edit in the current transaction, before changing the recorded values."""

    def record(self, transaction: Transaction, label: TextLike) -> None: ...


@dataclass(frozen=True, slots=True)
class _Projection[T]:
    history: History
    read: Callable[[], T]
    restore: Callable[[T], None]
    enabled: Callable[[], bool] | None

    @property
    def active(self) -> bool:
        return self.enabled is None or self.enabled()

    def record(self, transaction: Transaction, label: TextLike) -> None:
        with strong_read():
            if not self.active:
                return
            capture = _Capture(self, capture_label(label), self.read(), self.history._cleared)
        self.history._reserve(transaction, capture.committed)
        enlist(self.history, lambda: capture)


@dataclass(frozen=True, slots=True)
class _ProjectedEdit[T]:
    projection: _Projection[T]
    expected: T
    replacement: T

    def restore(self, revision: int) -> _ProjectedEdit[T]:
        projection = self.projection
        current = projection.active and projection.read() == self.expected
        projection.history._require_revision(revision)
        if not current:
            message = "the recorded value is no longer current"
            raise _ProjectionConflict(message)
        projection.restore(self.replacement)
        restored = projection.read() == self.replacement
        projection.history._require_revision(revision)
        if not restored:
            message = "restoring a history projection did not reproduce its recorded value"
            raise HistoryError(message)
        return _ProjectedEdit(projection, self.replacement, self.expected)


@dataclass(slots=True)
class _Capture[T]:
    """Read the final overlay during prepare so a failed selector can still abort the edit."""

    projection: _Projection[T]
    label: TextLike
    before: T
    cleared: int
    edit: _ProjectedEdit[T] | None = None

    def prepare(self, view: TransactionView) -> _ProjectedEdit[T] | None:
        if self.cleared != self.projection.history._cleared or not self.projection.active:
            return None
        after = self.projection.read()
        return None if after == self.before else _ProjectedEdit(self.projection, after, self.before)

    def describe_change(self, prepared: _ProjectedEdit[T] | None) -> None:
        return None

    def apply(self, prepared: _ProjectedEdit[T] | None) -> None:
        self.edit = prepared

    def finalize(self, prepared: _ProjectedEdit[T] | None) -> None:
        pass

    def abort(self, prepared: _ProjectedEdit[T] | None, cause: BaseException) -> None:
        pass

    def committed(self, commit: TransactionCommit) -> None:
        if self.edit is not None:
            self.projection.history._push(HistoryEntry(self.label, commit.context.transaction_id, self.edit))


class ReversibleOperation(Protocol):
    """A committed external change that can reverse itself.

    Implementations authorize and conditionally write in one domain transaction.
    Return the inverse of the actual committed reversal. Raise ReactiveConflictError
    only when no write occurred; other exceptions leave the outcome uncertain.
    """

    async def reverse(self) -> ReversibleOperation: ...


class HistoryError(SquidUiError, RuntimeError):
    """A history operation could not be honoured or was already reserved by this action."""


class _StaleReversal(HistoryError):
    """The stack changed while a synchronous reversal callback was running."""


class _ProjectionConflict(HistoryError):
    """The editor closed or its selected values changed since the edit."""


class HistoryEntryState(Enum):
    """Whether a recorded action can be undone, has been undone, or needs attention."""

    READY = "ready"
    REVERSING = "reversing"
    UNDONE = "undone"
    REAPPLYING = "reapplying"
    CONFLICTED = "conflicted"
    FAILED = "failed"
    NEEDS_RECONCILIATION = "needs_reconciliation"


class HistoryResultStatus(Enum):
    """The terminal result of one requested history operation."""

    APPLIED = "applied"
    EMPTY = "empty"
    STALE = "stale"
    CONFLICT = "conflict"
    FAILED = "failed"
    NEEDS_RECONCILIATION = "needs_reconciliation"


type Reversal = ReversalPlan | _ProjectedEdit[Any] | ReversibleOperation


@dataclass(slots=True, eq=False)
class HistoryEntry:
    """One retained committed change and how history reverses it."""

    label: TextLike
    original_transaction_id: TransactionId
    reversal: Reversal
    state: HistoryEntryState = HistoryEntryState.READY
    recorded_at: float = field(default_factory=time.monotonic)
    last_result: HistoryResult | None = None
    undo_transaction_id: TransactionId | None = None
    retention: HistoryLease | None = None
    superseded: bool = False
    """Whether a newer action was recorded since this entry's latest reversal began."""
    targets: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class HistoryResult:
    """A typed undo or redo result; conflict always means no state changed."""

    status: HistoryResultStatus
    entry: HistoryEntry | None = None
    transaction_id: TransactionId | None = None
    conflict: ConflictDetail | None = None
    error: Exception | None = None
    _traceback: TracebackType | None = field(init=False, default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.error is not None:
            # An uncertain outcome may be returned repeatedly until reconciled.
            object.__setattr__(self, "_traceback", self.error.__traceback__)

    @property
    def applied(self) -> bool:
        return self.status is HistoryResultStatus.APPLIED

    def unwrap(self) -> HistoryEntry | None:
        """Return the applied entry or raise the error that prevented the reversal."""
        if self.error is not None:
            raise self.error.with_traceback(self._traceback)
        if self.status is HistoryResultStatus.EMPTY:
            return None
        if not self.applied:
            raise HistoryError(self.status.value)
        return self.entry


@dataclass(frozen=True, slots=True)
class HistoryEntrySnapshot:
    """Safe diagnostic facts for one history entry."""

    label: str
    recorded_at: float
    transaction_id: str
    state: str
    conflict: str | None


@dataclass(frozen=True, slots=True)
class HistorySnapshot:
    """A read-only view of one history stack."""

    name: str
    limit: int
    undo: tuple[HistoryEntrySnapshot, ...]
    redo: tuple[HistoryEntrySnapshot, ...]


@dataclass(frozen=True, slots=True)
class HistoryRequest:
    """One undo or redo bound to the displayed stack, safe to run under a save lock."""

    direction: Literal["undo", "redo"]
    _history: History = field(repr=False)
    _enabled: Callable[[], bool] | None = field(repr=False)
    label: TextLike | None = field(init=False)
    available: bool = field(init=False)
    _revision: int = field(init=False)

    def __post_init__(self) -> None:
        if self.direction not in ("undo", "redo"):
            message = f"unknown history direction: {self.direction!r}"
            raise ValueError(message)
        stack = self._history
        stack._signal.track()
        entry = stack._select(stack._redoable if self.direction == "redo" else stack._undoable, None)
        object.__setattr__(self, "label", entry.label if entry is not None else None)
        object.__setattr__(self, "_revision", stack._signal.version)
        object.__setattr__(self, "available", stack._eligible(entry, self._enabled))

    async def run(self) -> HistoryResult:
        """Check the displayed revision after any earlier reversal has settled."""
        stack = self._history
        async with stack._operation_lock:
            redo = self.direction == "redo"
            entry = stack._select(stack._redoable if redo else stack._undoable, None)
            if (
                not self.available
                or self._revision != stack._signal.version
                or not stack._eligible(entry, self._enabled)
            ):
                return HistoryResult(HistoryResultStatus.STALE)
            return await stack._reverse(entry, redo=redo)


class History:
    """Keep recent actions available for undo and redo.

    Call record during an action handler to retain that action's committed changes.
    Failed actions add nothing. Undo reverses the recorded changes, and redo reverses
    the changes that undo actually made. Both use new transactions, so the default
    version checks detect later edits rather than silently replacing them.

    Recording a new action clears redo and evicts the oldest undo entries beyond
    limit. Eviction also releases any backend resources retained for those entries.
    """

    def __init__(self, *, limit: int = 20) -> None:
        if type(limit) is not int or limit < 1:
            message = "a history needs room for at least one entry"
            raise ValueError(message)
        self._signal = Signal()
        self._cleared = 0
        self._operation_lock = asyncio.Lock()
        self._reversing = False
        self.limit = limit
        self._undoable: list[HistoryEntry] = []
        self._redoable: list[HistoryEntry] = []

    @property
    def can_undo(self) -> bool:
        self._signal.track()
        return self._eligible(self._select(self._undoable, None), None)

    @property
    def can_redo(self) -> bool:
        self._signal.track()
        return self._eligible(self._select(self._redoable, None), None)

    @property
    def undo_label(self) -> TextLike | None:
        self._signal.track()
        return self._undoable[-1].label if self._undoable else None

    @property
    def redo_label(self) -> TextLike | None:
        self._signal.track()
        return self._redoable[-1].label if self._redoable else None

    @property
    def entries(self) -> tuple[HistoryEntry, ...]:
        self._signal.track()
        return tuple(self._undoable)

    @property
    def redoable(self) -> tuple[HistoryEntry, ...]:
        self._signal.track()
        return tuple(self._redoable)

    def snapshot(self, name: str) -> HistorySnapshot:
        self._signal.track()
        return HistorySnapshot(
            name,
            self.limit,
            tuple(_entry_snapshot(entry) for entry in self._undoable),
            tuple(_entry_snapshot(entry) for entry in self._redoable),
        )

    def project[T](
        self,
        *,
        read: Callable[[], T],
        restore: Callable[[T], None],
        enabled: Callable[[], bool] | None = None,
    ) -> HistoryRecorder:
        """Record just the selected local values. Call record before editing them.

        Read a stable snapshot from initialized reactive fields. Restore must
        synchronously write those values back while preserving unrelated state.
        A disabled projection skips recording and cannot be reversed.
        """
        return _Projection(self, read, restore, enabled)

    def record(self, transaction: Transaction, label: TextLike) -> None:
        """Reserve this history's entry for the supplied active transaction.

        The hook captures the whole successful action, including changes made before this
        call. Only one operation may reserve this history in an action. Undo and redo
        commits do not create another normal history entry.
        """

        label = capture_label(label)

        def committed(commit: TransactionCommit) -> None:
            plan = ReversalPlan.from_commit(commit)
            if plan.cells or plan.participants:
                self._push(HistoryEntry(label, commit.context.transaction_id, plan))

        self._reserve(transaction, committed)

    def record_operation(self, transaction: Transaction, label: TextLike, operation: ReversibleOperation) -> None:
        """Record a saved change without capturing incidental UI state.

        Pass the active transaction that successfully saved the change. The operation owns
        authorization, concurrency checks, and its inverse receipt.
        """
        label = capture_label(label)
        self._reserve(
            transaction,
            lambda commit: self._push(HistoryEntry(label, commit.context.transaction_id, operation)),
        )

    def accept_committed(
        self,
        label: TextLike,
        operation: ReversibleOperation,
        *,
        operation_id: TransactionId,
        targets: frozenset[str] = frozenset(),
    ) -> HistoryEntry:
        """Retain a confirmed external commit independently of the UI transaction.

        Use only after the application has established that the external write
        committed. A subsequent rendering error or UI rollback must not forget it.
        Repeated delivery returns the existing entry while it remains retained.
        """
        for entry in (*self._undoable, *self._redoable):
            if entry.original_transaction_id == operation_id:
                return entry
        entry = HistoryEntry(capture_label(label), operation_id, operation, targets=targets)
        self._push(entry)
        return entry

    def settle_reversal(self, transaction_id: TransactionId, *, inverse: ReversibleOperation | None) -> None:
        """Resolve an uncertain external reversal after the application checks its outcome.

        Identify the entry by its original action ID. Pass the committed inverse
        to finish moving it, or None after proving no write occurred.
        """
        for redo, stack in ((False, self._undoable), (True, self._redoable)):
            entry = self._select(stack, transaction_id)
            if entry is None or entry.state is not HistoryEntryState.NEEDS_RECONCILIATION:
                continue
            if inverse is None:
                entry.state = HistoryEntryState.UNDONE if redo else HistoryEntryState.READY
                entry.last_result = None
                self._drop_superseded_redo(entry)
                self._signal.notify()
            else:
                attempt = entry.last_result
                assert attempt is not None and attempt.transaction_id is not None
                self._applied(entry, inverse, redo=redo, transaction_id=attempt.transaction_id)
            return
        message = "only an uncertain retained reversal can be reconciled"
        raise HistoryError(message)

    def discard_targets(self, targets: frozenset[str]) -> None:
        """Forget matching receipts, including any currently awaiting a write."""
        removed = False
        for stack in (self._undoable, self._redoable):
            for entry in tuple(stack):
                if entry.targets & targets:
                    stack.remove(entry)
                    self._release_entry(entry)
                    removed = True
        if removed:
            self._signal.notify()

    def request(
        self, direction: Literal["undo", "redo"], *, enabled: Callable[[], bool] | None = None
    ) -> HistoryRequest:
        """Bind the next edit without exposing a mutable stack entry."""
        return HistoryRequest(direction, self, enabled)

    def _eligible(self, entry: HistoryEntry | None, enabled: Callable[[], bool] | None) -> bool:
        if self._reversing or entry is None or entry.state is HistoryEntryState.NEEDS_RECONCILIATION:
            return False
        # Both eligibility callbacks can change the stack, even under the
        # operation lock. Never apply or advertise a superseded entry.
        revision = self._signal.version
        if enabled is not None and not enabled():
            return False
        if isinstance(entry.reversal, _ProjectedEdit) and not entry.reversal.projection.active:
            return False
        return revision == self._signal.version

    def _require_revision(self, revision: int) -> None:
        if self._signal.version != revision:
            raise _StaleReversal

    async def undo(self, transaction_id: TransactionId | None = None) -> HistoryResult:
        """Reverse the latest action or select one by its original action ID."""
        async with self._operation_lock:
            return await self._reverse(self._select(self._undoable, transaction_id), redo=False)

    async def redo(self) -> HistoryResult:
        """Reverse what the latest undo actually changed."""
        async with self._operation_lock:
            return await self._reverse(self._select(self._redoable, None), redo=True)

    async def _reverse(self, entry: HistoryEntry | None, *, redo: bool) -> HistoryResult:
        if entry is None:
            return HistoryResult(HistoryResultStatus.EMPTY)
        if entry.state is HistoryEntryState.NEEDS_RECONCILIATION:
            assert entry.last_result is not None
            return entry.last_result

        active = current_transaction()
        if active is not None and active.readonly:
            message = "a read-only action cannot reverse an edit"
            raise ReactiveWriteError(message)
        context = TransactionContext.create(
            f"{'Redo' if redo else 'Undo'} {source_text(entry.label)}",
            kind=TransactionPurpose.REDO if redo else TransactionPurpose.UNDO,
            origin=Origin() if active is None else active.context.as_origin(),
            relation=TransactionRelation("reapplies" if redo else "reverses", entry.original_transaction_id),
        )

        def committed(result: ReversalResult) -> None:
            # Follow restored versions and move the entry before subscribers see the new values.
            for other in (*self._undoable, *self._redoable):
                if other is not entry and isinstance(other.reversal, ReversalPlan):
                    other.reversal = result.rebase(other.reversal)
            self._applied(entry, result.inverse, redo=redo, transaction_id=context.transaction_id)

        reversal = entry.reversal
        previous = entry.state
        entry.state = HistoryEntryState.REAPPLYING if redo else HistoryEntryState.REVERSING
        entry.superseded = False
        self._reversing = True
        # Announcing the reversal advances one revision. A listener can immediately
        # clear the history or supersede the requested entry before we apply it.
        revision = self._signal.version + 1
        self._signal.notify()
        try:
            self._require_revision(revision)
            if isinstance(reversal, ReversalPlan):
                reversal.apply(transaction_context=context, after_commit=committed)
            elif isinstance(reversal, _ProjectedEdit):
                with fresh_transaction(transaction_context=context) as tx:
                    restored = reversal.restore(revision)
                    tx.after_commit(
                        lambda _: self._applied(entry, restored, redo=redo, transaction_id=context.transaction_id)
                    )
            else:
                with fresh_transaction(transaction_context=context):
                    inverse = await reversal.reverse()
                self._applied(entry, inverse, redo=redo, transaction_id=context.transaction_id)
        except _StaleReversal:
            entry.state = previous
            return HistoryResult(HistoryResultStatus.STALE)
        except FreshTransactionError:
            entry.state = previous
            raise
        except (ReactiveConflictError, _ProjectionConflict) as error:
            entry.state = HistoryEntryState.CONFLICTED
            detail = error.detail if isinstance(error, ReactiveConflictError) else None
            entry.last_result = HistoryResult(
                HistoryResultStatus.CONFLICT, entry, context.transaction_id, detail, error
            )
        except BaseException as error:
            if isinstance(reversal, ReversalPlan | _ProjectedEdit):
                if isinstance(error, FrameworkIntegrityError) or not isinstance(error, Exception):
                    entry.state = previous
                    raise
                entry.state = HistoryEntryState.FAILED
                status = HistoryResultStatus.FAILED
            else:
                # The application may have committed even if the caller was cancelled.
                entry.state = HistoryEntryState.NEEDS_RECONCILIATION
                status = HistoryResultStatus.NEEDS_RECONCILIATION
            entry.last_result = HistoryResult(
                status, entry, context.transaction_id, error=error if isinstance(error, Exception) else None
            )
            if not isinstance(error, Exception):
                raise
        finally:
            self._reversing = False
            self._drop_superseded_redo(entry)
            self._signal.notify()
            # Invalidation and eviction may detach a receipt during an asynchronous reversal.
            if entry not in self._undoable and entry not in self._redoable:
                self._release_entry(entry)
        assert entry.last_result is not None
        return entry.last_result

    def _applied(self, entry: HistoryEntry, inverse: Reversal, *, redo: bool, transaction_id: TransactionId) -> None:
        source, destination = (self._redoable, self._undoable) if redo else (self._undoable, self._redoable)
        entry.state = HistoryEntryState.READY if redo else HistoryEntryState.UNDONE
        entry.last_result = HistoryResult(HistoryResultStatus.APPLIED, entry, transaction_id)
        if not redo:
            entry.undo_transaction_id = transaction_id
        if entry not in source:
            return
        source.remove(entry)
        if entry.superseded and not redo:
            # The newer action cleared redo, so the undone one must not return to it.
            self._release_entry(entry)
            if not self._reversing:
                self._signal.notify()
            return
        if entry.reversal is not inverse:
            previous = entry.retention
            entry.reversal = inverse
            entry.retention = inverse.retain() if isinstance(inverse, RetainsHistory) else None
            if previous is not None:
                previous.release()
        destination.append(entry)
        self._evict()
        if not self._reversing:
            self._signal.notify()

    def delete_conflicted(self, transaction_id: TransactionId | None = None) -> HistoryEntry | None:
        """Remove a matching conflicted entry without changing application state.

        With no action ID, inspect only the newest entry of each stack; this does not search
        past an unconflicted top entry.
        """
        for stack in (self._undoable, self._redoable):
            entry = self._select(stack, transaction_id)
            if entry is not None and entry.state is HistoryEntryState.CONFLICTED:
                stack.remove(entry)
                self._release_entry(entry)
                self._signal.notify()
                return entry
        return None

    def clear(self) -> None:
        """Release retained inverse leases and forget both stacks without changing application state."""
        self._cleared += 1
        if not (self._undoable or self._redoable):
            return
        for entry in (*self._undoable, *self._redoable):
            self._release_entry(entry)
        self._undoable.clear()
        self._redoable.clear()
        self._signal.notify()

    def _reserve(self, transaction: Transaction, callback: Callable[[TransactionCommit], None]) -> None:
        if transaction.readonly:
            message = "a read-only action changed nothing, so it has nothing to record"
            raise ReactiveWriteError(message)
        if transaction.has_hook(self):
            message = "this action already used this history; only one history operation is allowed"
            raise HistoryError(message)
        cleared = self._cleared

        def committed(commit: TransactionCommit) -> None:
            if cleared == self._cleared and commit.context.kind not in {
                TransactionPurpose.UNDO,
                TransactionPurpose.REDO,
            }:
                callback(commit)

        transaction.after_commit(committed, key=self)

    def _push(self, entry: HistoryEntry) -> None:
        if isinstance(entry.reversal, RetainsHistory):
            entry.retention = entry.reversal.retain()
        for other in (*self._undoable, *self._redoable):
            other.superseded = True
        self._undoable.append(entry)
        self._evict()
        # A redo that is still running, or whose outcome is unknown, may have applied its
        # change. Keep it until that is settled so the change can still be undone.
        kept: list[HistoryEntry] = []
        for candidate in self._redoable:
            if candidate.state in {HistoryEntryState.REAPPLYING, HistoryEntryState.NEEDS_RECONCILIATION}:
                kept.append(candidate)
            else:
                self._release_entry(candidate)
        self._redoable[:] = kept
        self._signal.notify()

    def _evict(self) -> None:
        """Forget the oldest undo entries beyond the limit."""
        evicted = self._undoable[: max(0, len(self._undoable) - self.limit)]
        del self._undoable[: len(evicted)]
        for entry in evicted:
            self._release_entry(entry)

    def _drop_superseded_redo(self, entry: HistoryEntry) -> None:
        """Forget a redo that changed nothing after a newer action cleared redo."""
        if entry.superseded and entry.state is not HistoryEntryState.NEEDS_RECONCILIATION and entry in self._redoable:
            self._redoable.remove(entry)
            self._release_entry(entry)

    @staticmethod
    def _release_entry(entry: HistoryEntry) -> None:
        if entry.state in {HistoryEntryState.REVERSING, HistoryEntryState.REAPPLYING}:
            return
        if entry.retention is not None:
            entry.retention.release()
            entry.retention = None

    @staticmethod
    def _select(stack: list[HistoryEntry], transaction_id: TransactionId | None) -> HistoryEntry | None:
        if transaction_id is None:
            return stack[-1] if stack else None
        return next((entry for entry in reversed(stack) if entry.original_transaction_id == transaction_id), None)


class HistoryField:
    """Give each component instance its own lazily initialized action history."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._slot = ""

    def __set_name__(self, owner: type, name: str) -> None:
        self._slot = f"__history_{name}"

    @overload
    def __get__(self, instance: None, owner: type | None = None) -> Self: ...

    @overload
    def __get__(self, instance: object, owner: type | None = None) -> History: ...

    def __get__(self, instance: object | None, owner: type | None = None) -> Self | History:
        """Return the descriptor on the class, or lazily create the instance's history."""
        if instance is None:
            return self
        # Cache outside declared state: history manages its own observation and transaction hooks.
        stack = instance.__dict__.get(self._slot)
        if stack is None:
            stack = History(limit=self._limit)
            instance.__dict__[self._slot] = stack
        return stack


def history(*, limit: int = 20) -> HistoryField:
    """Declare a separate undo/redo stack for each instance.

    Assign this at class scope, for example ``edits = history(limit=20)``.
    The stack is created on first access. Clear it when its retained backend undo
    resources are no longer needed.
    """
    return HistoryField(limit)


def inspect_histories(owner: object) -> tuple[HistorySnapshot, ...]:
    """Snapshot declared histories, creating their per-instance stacks on first inspection."""
    declarations: dict[str, object] = {}
    for klass in reversed(type(owner).__mro__):
        declarations.update(vars(klass))
    return tuple(
        stack.snapshot(name)
        for name, field in declarations.items()
        if isinstance(field, HistoryField) and isinstance(stack := getattr(owner, name), History)
    )


def _entry_snapshot(entry: HistoryEntry) -> HistoryEntrySnapshot:
    result = entry.last_result
    conflict = None
    if result is not None and result.status is HistoryResultStatus.CONFLICT:
        conflict = str(result.conflict or result.error)
    return HistoryEntrySnapshot(
        source_text(entry.label), entry.recorded_at, str(entry.original_transaction_id), entry.state.value, conflict
    )


__all__ = [
    "History",
    "HistoryEntry",
    "HistoryEntrySnapshot",
    "HistoryEntryState",
    "HistoryError",
    "HistoryRecorder",
    "HistoryRequest",
    "HistoryResult",
    "HistoryResultStatus",
    "HistorySnapshot",
    "Reversal",
    "ReversibleOperation",
    "history",
    "inspect_histories",
]
