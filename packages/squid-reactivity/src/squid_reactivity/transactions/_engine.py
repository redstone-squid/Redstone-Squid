"""Coordinate the lifetime of a transaction in _TransactionEngine.run().

For existing models, _write() routes assignments to stage() and reads
consult the corresponding _Staged entry. During preparation participants
use _FrozenTransactionView to inspect both staged and committed values.

commit() separates failures that can still roll back from failures after
publication. Both commit and rollback close the private view before delivery.
"""

import asyncio
import inspect
import logging
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from threading import Thread, current_thread
from typing import TYPE_CHECKING, Any, override

from squid_reactivity._access import (
    _CURRENT_TRANSACTION,
    ReactiveStateOwner,
    _active,
    _check_write,
    _current_task,
    _current_transaction,
    block_writes,
    relaxed_read,
)
from squid_reactivity._cells import _MISSING, CellAddress, _Cell, _Missing
from squid_reactivity._errors import (
    FrameworkIntegrityError,
    ReactiveConflictError,
    ReactiveWriteError,
    StaleReactiveContextError,
    TransactionValidationError,
    UndeclaredStateError,
)
from squid_reactivity._runtime import _runtime
from squid_reactivity._tracking import _WriteVersion
from squid_reactivity.transactions._context import (
    ExceptionReport,
    TransactionContext,
    continuation_callback,
    in_continuation,
)
from squid_reactivity.transactions._events import (
    emit_causal_event,
    emit_continuation_failure,
    has_validation_observers,
)
from squid_reactivity.transactions._participants import TransactionParticipant, TransactionView, _Participants
from squid_reactivity.transactions._results import (
    CellPatch,
    CellPatchSet,
    CellTarget,
    ChangeReport,
    CommitSequence,
    ConflictDetail,
    RollbackReason,
    SlotValue,
    TransactionCommit,
    TransactionResult,
    TransactionRollback,
)
from squid_reactivity.transactions._snapshots import Validation

if TYPE_CHECKING:
    from squid_reactivity._access import _ReadConsistency
    from squid_reactivity._computed import _ComputedCache, _ComputedNode
    from squid_reactivity.resources import Resource, _ResourceView
    from squid_reactivity.subscriptions import _QueuedConsumer
    from squid_reactivity.transactions._scope import Transaction

_log = logging.getLogger(__name__)


@dataclass(slots=True)
class _TransactionEngine:
    """Keep staged writes, read checks and private caches for one transaction."""

    handle: Transaction
    closed: bool = False
    deferred_listeners: dict[_QueuedConsumer, None] = field(default_factory=dict)
    owner_thread: Thread = field(default_factory=current_thread)
    owner_task: object | None = field(default_factory=_current_task)
    """The task that opened this transaction, or `None` outside a running loop."""
    computed_caches: dict[tuple[_ComputedNode, _ReadConsistency], _ComputedCache] = field(default_factory=dict)
    """Computed results for this overlay, released when it closes."""
    resource_views: dict[Resource[Any], _ResourceView[Any]] = field(default_factory=dict)
    """Private loads and dependency checks, including in read-only transactions."""
    writes: dict[_Cell[Any], _Staged[Any]] = field(default_factory=dict)
    source_versions: dict[_Cell[Any], _WriteVersion] = field(default_factory=dict)
    """Versions of state that participants hold themselves and have staged changes to."""
    participant_writes: set[_Cell[Any]] = field(default_factory=set)
    """Version cells written by participants, checked like ordinary field writes."""
    observed: dict[_Cell[Any], int] = field(default_factory=dict)
    """Committed versions this transaction read out of addressed cells, first read per cell.

    Keep reads even before their cells are written: a later write makes the first
    observed version a commit precondition.
    """
    strong: dict[_Cell[Any], int] = field(default_factory=dict)
    """The subset of `observed` taken inside `strong_read()`, which must still hold at commit."""
    preconditions: dict[_Cell[Any], int] = field(default_factory=dict)
    # Identity keys support unhashable owners; values retain them in first-write order.
    changed: dict[int, tuple[ReactiveStateOwner, list[CellAddress]]] = field(default_factory=dict)
    # Held by strong reference, so an id cannot be recycled while this transaction runs.
    born: dict[int, object] = field(default_factory=dict)
    hooks: list[tuple[object | None, type[TransactionResult] | None, Callable[[Any], None]]] = field(
        default_factory=list
    )
    """Outcome callbacks as (key, outcome they wait for or None for either, callback)."""
    participants: _Participants = field(default_factory=_Participants)
    write_block: str | None = None
    """Why state may not be written right now, while the transaction itself stays open."""
    validation: Validation | None = None

    @property
    def context(self) -> TransactionContext:
        return self.handle.context

    @property
    def readonly(self) -> bool:
        return self.handle.readonly

    @contextmanager
    def run(self) -> Generator[Transaction]:
        """Keep the origin active through callbacks, but close the write scope at block exit."""
        with self.context.as_origin().activate():
            try:
                with _CURRENT_TRANSACTION.set(self):
                    yield self.handle
            except BaseException as error:
                with _runtime.hold():
                    self.rollback(error)
                    self.release()
                raise

            # Deliver queued listeners only after notifications and result hooks.
            with _runtime.hold():
                try:
                    self.commit()
                finally:
                    self.release()

    def commit(self) -> None:
        """Publish staged work and deliver its outcome, preserving the commit on later failure."""
        try:
            commit = self.prepare()
            self.publish(commit.patches)
        except BaseException as error:
            self.rollback(error, during_commit=True)
            raise

        # Cells are published. A failed participant can damage the commit, but
        # rolling back here would misrepresent changes that are already visible.
        try:
            self.close()
            if commit.patches:
                _runtime.bump_epoch()
            self.participants.apply()
        except BaseException as error:
            damaged = replace(commit, tags=frozenset({RollbackReason.FRAMEWORK_INTEGRITY_FAILURE.value}))
            self._deliver_result(damaged, run_hooks=False)
            message = f"an infallible transaction adapter failed after the commit point: {error}"
            raise FrameworkIntegrityError(message) from error
        try:
            self.finalize_commit(commit)
        finally:
            self._deliver_result(commit)

    def prepare(self) -> TransactionCommit:
        """Validate the overlay and freeze the changes to publish."""
        # Only the owner publishes settled loads, including those resolved by
        # child tasks. Drop losing views before validating their parents.
        if not self.readonly:
            for resource, local in tuple(self.resource_views.items()):
                if local.superseded:
                    del self.resource_views[resource]
                    _runtime.bump_epoch()
                elif local.change == "load":
                    self.participants.enlist(resource, lambda local=local: local)
        self.check_preconditions()
        if self.participants:
            # Participants can inspect the overlay. Validation has already run,
            # so freeze writes and exclude these reads from conflict checks.
            with (
                _CURRENT_TRANSACTION.set(self),
                block_writes("a transaction participant cannot write while preparing"),
                relaxed_read(),
            ):
                changes = self.participants.prepare(_FrozenTransactionView(self))
        else:
            changes = ()
        _runtime.sequence += 1
        committed_at = datetime.now(UTC)
        return TransactionCommit(
            self.context,
            CommitSequence(_runtime.identity, _runtime.sequence),
            committed_at,
            committed_at - self.context.started_at,
            self.patches(),
            changes,
        )

    def publish(self, patches: CellPatchSet) -> None:
        """Install exactly the values and versions recorded in the publication plan."""
        for entry, patch in zip(self.writes.values(), patches, strict=True):
            entry.cell.value = patch.after.raw()
            # Adopt the exact write that readers saw. No cache needs rebasing
            # when a competing commit advanced the final version number.
            entry.version.number = patch.after_version
            entry.cell.revision = entry.version

    def finalize_commit(self, commit: TransactionCommit) -> None:
        """Notify reactive consumers after publication, isolating continuation failures."""
        if not self.changed and not self.participants:
            return
        for owner, addresses in self.changed.values():
            try:
                owner._state_changed(addresses)
            except Exception as error:
                _log.exception("a reactive owner failed to process its committed state")
                emit_continuation_failure(
                    commit,
                    "notification",
                    f"{type(owner).__qualname__}._state_changed",
                    error,
                )
        self.participants.finalize(commit)

    def rollback(self, error: BaseException, *, during_commit: bool = False) -> None:
        """Discard staged work, record the failure, and deliver rollback callbacks."""
        assert not self.closed
        self.close()
        errors = self.participants.abort(error)
        for owner, _ in reversed(self.changed.values()):
            try:
                owner._state_rolled_back()
            except Exception as cleanup_error:
                errors.append(ExceptionReport.capture(cleanup_error))
                _log.exception("a reactive owner failed to process its rolled-back state")
        if self.writes:
            _runtime.bump_epoch()

        rolled_back_at = datetime.now(UTC)
        rollback = TransactionRollback(
            self.context,
            rolled_back_at,
            rolled_back_at - self.context.started_at,
            _rollback_reason(error, during_commit=during_commit),
            error.detail if isinstance(error, ReactiveConflictError) else None,
            ExceptionReport.capture(error),
            ChangeReport(len(self.writes), len(self.participants)),
            tuple(errors),
        )
        self._deliver_result(rollback)

    def close(self) -> None:
        """Release the overlay and queue its listeners under the outcome delivery hold."""
        self.closed = True
        self.computed_caches.clear()
        self.resource_views.clear()
        _runtime.listeners.update(self.deferred_listeners)
        self.deferred_listeners.clear()

    def release(self) -> None:
        """Forget the finished work. A child task's context can keep this engine alive much longer."""
        self.writes.clear()
        self.source_versions.clear()
        self.participant_writes.clear()
        self.observed.clear()
        self.strong.clear()
        self.preconditions.clear()
        self.changed.clear()
        self.born.clear()
        self.hooks.clear()
        self.participants = _Participants()

    def _deliver_result(self, result: TransactionResult, *, run_hooks: bool = True) -> None:
        self.handle._result = result
        emit_causal_event(result, validation=self.validation)

        if not run_hooks:
            return

        # Hooks for this outcome run before those for either outcome, each in registration order.
        callbacks = [callback for _, outcome, callback in self.hooks if outcome is type(result)]
        callbacks += [callback for _, outcome, callback in self.hooks if outcome is None]
        if not callbacks:
            return
        with continuation_callback():
            for callback in callbacks:
                try:
                    callback_result = callback(result)
                    if inspect.isawaitable(callback_result):
                        if inspect.iscoroutine(callback_result):
                            callback_result.close()
                        message = "transaction continuation hooks must be synchronous; start an operation instead"
                        raise TypeError(message)  # noqa: TRY301
                except Exception as error:
                    _log.exception("a transaction continuation hook failed")
                    emit_continuation_failure(
                        result,
                        "hook",
                        getattr(callback, "__qualname__", type(callback).__qualname__),
                        error,
                    )

    def writable(self) -> bool:
        """Whether this transaction is open and the caller owns it.

        Read-only and temporary write restrictions are checked separately by stage.
        """
        return (
            self.owner_thread is current_thread()
            and not self.closed
            and (self.owner_task is None or self.owner_task is _current_task())
        )

    def reject_stale(self, what: str) -> None:
        """Raise an error identifying the finished transaction or wrong task."""
        if self.closed:
            message = (
                f"{what} was written through a transaction that has already finished. The write "
                f"came from a task that was started inside the transaction and outlived it, so "
                f"nothing would publish it: write from the task that opened the transaction before "
                f"its block exits, or start the task outside the block."
            )
        else:
            message = (
                f"{what} was written from a task other than the one that opened its transaction. "
                f"Sibling tasks staging into one overlay make what commits depend on scheduling: "
                f"write from the task that opened the transaction, or start each branch outside "
                f"the block so it can open its own."
            )
        raise StaleReactiveContextError(message)

    def note_born(self, owner: object) -> None:
        """Record an object created after this transaction began."""
        self.born[id(owner)] = owner

    def created(self, owner: object) -> bool:
        return id(owner) in self.born

    def staged[ValueT](self, cell: _Cell[ValueT]) -> _Staged[ValueT] | None:
        """This transaction's pending write to `cell`, if it has made one."""
        # stage() stores each value under its matching cell; the dictionary erases
        # their shared type only so it can hold fields of different types.
        return self.writes.get(cell)

    def observe(self, cell: _Cell[Any], *, strong: bool, version: int | None = None) -> None:
        """Record the first committed version read from a shared cell.

        Strong reads have a separate first-read version. An earlier ordinary read
        must not become a precondition just because a later read is strong.
        """
        seen = cell.version if version is None else version
        self.observed.setdefault(cell, seen)
        if strong:
            self.strong.setdefault(cell, seen)

    def require_version(self, cell: _Cell[Any], version: int) -> None:
        existing = self.preconditions.get(cell)
        if existing is not None and existing != version:
            detail = ConflictDetail(cell.label, existing, version)
            raise ReactiveConflictError(detail, "incompatible inverse preconditions")
        self.preconditions[cell] = version

    def rebase_checks(self, cell: _Cell[Any], before: int) -> None:
        """Keep the transaction's own write to an object it created from failing its version checks."""
        for checks in (self.strong, self.preconditions):
            if checks.get(cell) == before:
                checks[cell] = cell.version

    def stage[ValueT](
        self, owner: ReactiveStateOwner, name: str, cell: _Cell[ValueT], value: ValueT | _Missing
    ) -> None:
        """Hold a write for commit, visible only to readers of this transaction."""
        if self.write_block is not None:
            raise ReactiveWriteError(self.write_block)
        if self.readonly:
            message = "read-only transactions cannot write reactive state"
            raise ReactiveWriteError(message)
        entry = self.staged(cell)
        if entry is None:
            self.writes[cell] = _Staged(owner, name, cell, value, _WriteVersion(cell.version + 1), cell.reversible)
            address = cell.address
            assert isinstance(address, CellAddress)
            changes = self.changed.get(id(owner))
            if changes is None:
                self.changed[id(owner)] = (owner, [address])
            else:
                changes[1].append(address)
        else:
            entry.value = value
            entry.version = _WriteVersion(entry.version.number + 1)
            entry.reversible = entry.reversible and cell.reversible
        # The staged version is what a read inside this transaction reports, so a computed that
        # sampled it has to be told the world moved even though nothing is published yet.
        _runtime.bump_epoch()

    def enlist[ParticipantT: TransactionParticipant[Any]](
        self, key: object, factory: Callable[[], ParticipantT]
    ) -> ParticipantT:
        """Return this transaction's participant for `key`, creating it on first use.

        The guards run on every call, not just the first: a participant enlisted before a
        `block_writes` region may not keep staging writes inside one.
        """
        if not self.writable():
            self.reject_stale("a transaction participant")
        if self.write_block is not None:
            raise ReactiveWriteError(self.write_block)
        if self.readonly:
            message = "read-only transactions cannot stage writes"
            raise ReactiveWriteError(message)
        return self.participants.enlist(key, factory)

    def add_hook[ResultT: TransactionResult](
        self, outcome: type[ResultT] | None, callback: Callable[[ResultT], None], *, key: object | None
    ) -> None:
        """Call `callback` after an `outcome` result, or after either result when it is None."""
        if not self.writable():
            self.reject_stale("a result hook")
        if key is not None and self.has_hook(key):
            message = f"{key!r} already registered a result hook for this transaction"
            raise RuntimeError(message)
        self.hooks.append((key, outcome, callback))

    def has_hook(self, key: object) -> bool:
        return any(registered is key for registered, _, _ in self.hooks)

    def check_preconditions(self) -> None:
        """Check required versions before publishing writes or participant changes.

        Reads of cells this transaction also writes are checked automatically. Strong
        reads and explicit patch preconditions are checked even when their cells
        are not written. Ordinary reads of cells that remain unwritten impose no
        precondition. Blind writes have no read precondition, so the last commit wins.
        """
        required: dict[_Cell[Any], int] = {}
        if self.writes or self.participants:
            required = {
                cell: version
                for cell, version in self.observed.items()
                if cell in self.writes or cell in self.participant_writes
            }
            required.update(self.strong)
            required.update(self.preconditions)
        if has_validation_observers():
            self.validation = Validation._capture(required, strong=self.strong, explicit=self.preconditions)
        for cell, version in required.items():
            if cell.version == version:
                continue
            detail = ConflictDetail(cell.label, version, cell.version)
            message = (
                f"{cell.label} changed while this transaction was running: expected version "
                f"{version}, found {cell.version}. Nothing was published."
            )
            raise ReactiveConflictError(detail, message)

    def patches(self) -> CellPatchSet:
        """Freeze the physical slot lineage written by this transaction."""
        if not self.writes:
            return CellPatchSet()
        return CellPatchSet(
            tuple(
                CellPatch(
                    CellTarget(entry.owner, entry.name, entry.cell),
                    SlotValue.from_raw(entry.cell.value),
                    SlotValue.from_raw(entry.value),
                    entry.cell.version,
                    max(entry.version.number, entry.cell.version + 1),
                    reversible=entry.reversible,
                )
                for entry in self.writes.values()
            )
        )


@dataclass(slots=True)
class _Staged[ValueT]:
    """A pending replacement with a revision for reads inside its transaction.

    Rollback discards the entry. Publication determines committed version lineage
    from the cell being replaced, which may have changed since staging began.
    """

    owner: ReactiveStateOwner
    name: str
    cell: _Cell[ValueT]
    value: ValueT | _Missing
    version: _WriteVersion
    reversible: bool
    default: ValueT | _Missing = _MISSING
    """The declared default this transaction reads while the staged value is empty."""


@dataclass(frozen=True, slots=True)
class _FrozenTransactionView(TransactionView):
    """Expose staged and committed values while participant preparation freezes writes.

    This is a read-only view of the engine's overlay, not a copy of cell values.
    Participants should use it only during prepare().
    """

    transaction: _TransactionEngine

    @property
    @override
    def context(self) -> TransactionContext:
        return self.transaction.context

    @override
    def read_staged(self, target: CellTarget) -> SlotValue:
        _, cell = target.resolve(-1)
        staged = self.transaction.staged(cell)
        return SlotValue.from_raw(cell.value if staged is None else staged.value)

    @override
    def read_committed(self, target: CellTarget) -> SlotValue:
        _, cell = target.resolve(-1)
        return SlotValue.from_raw(cell.value)


def _write[ValueT](owner: ReactiveStateOwner, name: str, cell: _Cell[ValueT], value: ValueT | _Missing) -> None:
    """Stage a field write, or publish it immediately outside a transaction.

    Writes to objects created inside the transaction also publish immediately: those
    objects had no earlier state for the transaction to restore.
    """
    _check_write(owner, name)
    current = _current_transaction()
    if current is None and in_continuation():
        message = (
            "a result callback or change listener cannot assign reactive state directly; open a new transaction(...)"
        )
        raise ReactiveWriteError(message)
    if current is not None and not current.writable():
        current.reject_stale(f"{type(owner).__name__}.{name}")
    if current is None or current.created(owner):
        with _runtime.hold():
            before = cell.version
            cell.write(value)
            if current is not None:
                current.rebase_checks(cell, before)
            # The value is already published, so a failing owner cannot fail the assignment,
            # just as it cannot fail a commit in `finalize_commit`.
            try:
                address = cell.address
                assert isinstance(address, CellAddress)
                owner._state_changed((address,))
            except Exception:
                _log.exception("a reactive owner failed to process its committed state")
        return
    current.stage(owner, name, cell, value)


def report_undeclared_write(owner: object, name: str) -> None:
    """Reject writes to undeclared attributes during a transaction.

    Those writes cannot be rolled back or trigger reactive updates. Objects
    created inside the transaction are exempt so their constructors can run.
    """
    current = _active()
    if current is None or current.created(owner):
        return
    label = f"{type(owner).__name__}.{name}"
    if current.write_block is not None:
        message = f"{current.write_block} ({label})"
        raise ReactiveWriteError(message)
    if current.readonly:
        message = f"read-only transactions cannot write reactive state ({label})"
        raise ReactiveWriteError(message)
    message = (
        f"{label} was assigned inside a transaction but is not declared state: it would not be "
        f"rolled back if the transaction failed, and its readers would not be notified. "
        f"Declare it with state()."
    )
    raise UndeclaredStateError(message)


def _rollback_reason(error: BaseException, *, during_commit: bool) -> RollbackReason:
    if isinstance(error, asyncio.CancelledError):
        return RollbackReason.CANCELLED
    if isinstance(error, ReactiveConflictError):
        return RollbackReason.CONFLICT
    if isinstance(error, TransactionValidationError):
        return RollbackReason.VALIDATION_FAILED
    if during_commit:
        return RollbackReason.PARTICIPANT_PREPARE_FAILED
    return RollbackReason.BLOCK_EXCEPTION
