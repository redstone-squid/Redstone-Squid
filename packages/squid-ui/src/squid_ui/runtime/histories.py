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
from typing import Protocol, Self, overload

from squid_reactivity import ReactiveConflictError, ReactiveWriteError, Signal
from squid_reactivity.transactions import (
    ConflictDetail,
    FrameworkIntegrityError,
    FreshTransactionError,
    HistoryLease,
    RetainsHistory,
    ReversalPlan,
    ReversalResult,
    Transaction,
    TransactionCommit,
    TransactionContext,
    TransactionId,
    TransactionPurpose,
    TransactionRelation,
    current_transaction,
    fresh_transaction,
)
from squid_ui.authoring.semantic import ActionRow
from squid_ui.chrome import DEFAULT_CHROME, Chrome
from squid_ui.content.text import TextLike, source_text
from squid_ui.errors import SquidUiError
from squid_ui.factories import action, action_row
from squid_ui.interactions import ActionEvent


class ReversibleOperation(Protocol):
    """A committed external change that can reverse itself.

    Implementations authorize and conditionally write in one domain transaction.
    Return the inverse of the actual committed reversal. Raise ReactiveConflictError
    only when no write occurred; other exceptions leave the outcome uncertain.
    """

    async def reverse(self) -> ReversibleOperation: ...


class HistoryError(SquidUiError, RuntimeError):
    """A history operation could not be honoured or was already reserved by this action."""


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
    CONFLICT = "conflict"
    FAILED = "failed"
    NEEDS_RECONCILIATION = "needs_reconciliation"


type Reversal = ReversalPlan | ReversibleOperation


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
    targets: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class HistoryResult:
    """A typed undo or redo result; conflict always means no state changed."""

    status: HistoryResultStatus
    entry: HistoryEntry | None = None
    transaction_id: TransactionId | None = None
    conflict: ConflictDetail | None = None
    error: Exception | None = None

    @property
    def applied(self) -> bool:
        return self.status is HistoryResultStatus.APPLIED


type UndoResult = HistoryResult
type RedoResult = HistoryResult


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
        if limit < 1:
            message = "a history needs room for at least one entry"
            raise ValueError(message)
        self._signal = Signal()
        self._operation_lock = asyncio.Lock()
        self.limit = limit
        self._undoable: list[HistoryEntry] = []
        self._redoable: list[HistoryEntry] = []

    @property
    def can_undo(self) -> bool:
        self._signal.track()
        return bool(self._undoable)

    @property
    def can_redo(self) -> bool:
        self._signal.track()
        return bool(self._redoable)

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

    def record(self, transaction: Transaction, label: TextLike) -> None:
        """Reserve this history's entry for the supplied active transaction.

        The hook captures the whole successful action, including changes made before this
        call. Only one operation may reserve this history in an action. Undo and redo
        commits do not create another normal history entry.
        """

        def committed(commit: TransactionCommit) -> None:
            if commit.context.kind in {TransactionPurpose.UNDO, TransactionPurpose.REDO}:
                return
            plan = ReversalPlan.from_commit(commit)
            if plan.cells or plan.participants:
                self._push(HistoryEntry(label, commit.context.transaction_id, plan))

        self._reserve(transaction, committed)

    def record_operation(self, transaction: Transaction, label: TextLike, operation: ReversibleOperation) -> None:
        """Record a saved change without capturing incidental UI state.

        Pass the active transaction that successfully saved the change. The operation owns
        authorization, concurrency checks, and its inverse receipt.
        """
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
        entry = HistoryEntry(label, operation_id, operation, targets=targets)
        self._push(entry)
        return entry

    def settle_reversal(self, transaction_id: TransactionId, *, inverse: ReversibleOperation | None) -> None:
        """Resolve an uncertain external reversal after the application checks its outcome.

        Pass the committed inverse to finish moving the entry, or None after
        proving no write occurred. No external operation is executed here.
        """
        for redo, stack in ((False, self._undoable), (True, self._redoable)):
            entry = self._select(stack, transaction_id)
            if entry is None or entry.state is not HistoryEntryState.NEEDS_RECONCILIATION:
                continue
            if inverse is None:
                entry.state = HistoryEntryState.UNDONE if redo else HistoryEntryState.READY
                entry.last_result = None
                self._signal.notify()
            else:
                self._applied(entry, inverse, redo=redo)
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

    async def undo(self, transaction_id: TransactionId | None = None) -> UndoResult:
        """Reverse the latest action or select one by its original action ID."""
        async with self._operation_lock:
            return await self._reverse(self._select(self._undoable, transaction_id), redo=False)

    async def redo(self) -> RedoResult:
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
        context = TransactionContext.create(
            f"{'Redo' if redo else 'Undo'} {source_text(entry.label)}",
            kind=TransactionPurpose.REDO if redo else TransactionPurpose.UNDO,
            cause=None if active is None else active.context.causal_ref(),
            root_transaction_id=None if active is None else active.context.root_transaction_id,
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
        try:
            if isinstance(reversal, ReversalPlan):
                reversal.apply(transaction_context=context, after_commit=committed)
            else:
                with fresh_transaction(transaction_context=context):
                    inverse = await reversal.reverse()
                self._applied(entry, inverse, redo=redo, transaction_id=context.transaction_id)
        except FreshTransactionError:
            entry.state = previous
            raise
        except ReactiveConflictError as error:
            entry.state = HistoryEntryState.CONFLICTED
            entry.last_result = HistoryResult(
                HistoryResultStatus.CONFLICT, entry, context.transaction_id, error.detail, error
            )
            self._signal.notify()
        except BaseException as error:
            if isinstance(reversal, ReversalPlan):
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
            self._signal.notify()
            if not isinstance(error, Exception):
                raise
        finally:
            # Invalidation and eviction may detach a receipt during an asynchronous reversal.
            if entry not in self._undoable and entry not in self._redoable:
                self._release_entry(entry)
        assert entry.last_result is not None
        return entry.last_result

    def _applied(
        self, entry: HistoryEntry, inverse: Reversal, *, redo: bool, transaction_id: TransactionId | None = None
    ) -> None:
        source, destination = (self._redoable, self._undoable) if redo else (self._undoable, self._redoable)
        entry.state = HistoryEntryState.READY if redo else HistoryEntryState.UNDONE
        entry.last_result = HistoryResult(HistoryResultStatus.APPLIED, entry, transaction_id)
        if not redo:
            entry.undo_transaction_id = transaction_id
        if entry not in source:
            return
        source.remove(entry)
        if entry.reversal is not inverse:
            previous = entry.retention
            entry.reversal = inverse
            entry.retention = inverse.retain() if isinstance(inverse, RetainsHistory) else None
            if previous is not None:
                previous.release()
        destination.append(entry)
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
        transaction.after_commit(callback, key=self)

    def _push(self, entry: HistoryEntry) -> None:
        if isinstance(entry.reversal, RetainsHistory):
            entry.retention = entry.reversal.retain()
        self._undoable.append(entry)
        evicted = self._undoable[: max(0, len(self._undoable) - self.limit)]
        for candidate in evicted:
            self._release_entry(candidate)
        del self._undoable[: len(evicted)]
        for candidate in self._redoable:
            self._release_entry(candidate)
        self._redoable.clear()
        self._signal.notify()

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


def history_actions(stack: History, *, key: str = "history", chrome: Chrome = DEFAULT_CHROME) -> ActionRow:
    """Build ordinary controls for the history's current LIFO entries."""

    async def undo(event: ActionEvent) -> None:
        await stack.undo()

    async def redo(event: ActionEvent) -> None:
        await stack.redo()

    return action_row(
        action(chrome.undo, undo, key=f"{key}.undo", available=stack.can_undo),
        action(chrome.redo, redo, key=f"{key}.redo", available=stack.can_redo),
        key=key,
    )


def inspect_histories(owner: object) -> tuple[HistorySnapshot, ...]:
    """Snapshot declared histories, creating their per-instance stacks on first inspection."""
    snapshots: list[HistorySnapshot] = []
    for klass in reversed(type(owner).__mro__):
        for name, descriptor in vars(klass).items():
            if isinstance(descriptor, HistoryField):
                snapshots.append(getattr(owner, name).snapshot(name))
    return tuple(snapshots)


def _entry_snapshot(entry: HistoryEntry) -> HistoryEntrySnapshot:
    conflict = (
        None if entry.last_result is None or entry.last_result.conflict is None else str(entry.last_result.conflict)
    )
    return HistoryEntrySnapshot(
        source_text(entry.label), entry.recorded_at, str(entry.original_transaction_id), entry.state.value, conflict
    )


__all__ = [
    "History",
    "HistoryEntry",
    "HistoryEntrySnapshot",
    "HistoryEntryState",
    "HistoryError",
    "HistoryResult",
    "HistoryResultStatus",
    "HistorySnapshot",
    "RedoResult",
    "Reversal",
    "ReversibleOperation",
    "UndoResult",
    "history",
    "history_actions",
    "inspect_histories",
]
