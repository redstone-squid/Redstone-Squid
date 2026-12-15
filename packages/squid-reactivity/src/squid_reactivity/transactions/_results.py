"""Describe committed changes and rolled-back work.

TransactionCommit pairs a CellPatchSet for model fields with a sequence of
TransactionContribution objects for participants. Each contribution supplies
a ChangeToken so _reversal can ask the participant to undo its own changes.
TransactionRollback records the cause and how much work was discarded.
"""

import uuid
import weakref
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Protocol, runtime_checkable

from squid_reactivity._access import (
    ReactiveStateOwner,
)
from squid_reactivity._cells import _MISSING, _Cell
from squid_reactivity._errors import (
    ReactiveConflictError,
)
from squid_reactivity.transactions._context import ExceptionReport, TransactionContext


@dataclass(frozen=True, slots=True)
class TransactionCommit:
    """The immutable in-process record of a transaction that crossed the commit point."""

    context: TransactionContext
    sequence: CommitSequence
    committed_at: datetime
    duration: timedelta
    patches: CellPatchSet
    participant_changes: tuple[TransactionContribution, ...] = ()
    tags: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class TransactionRollback:
    """The result of a transaction that discarded its staged writes."""

    context: TransactionContext
    rolled_back_at: datetime
    duration: timedelta
    reason: RollbackReason
    conflict: ConflictDetail | None
    exception: ExceptionReport | None
    staged_report: ChangeReport
    cleanup_errors: tuple[ExceptionReport, ...] = ()


type TransactionResult = TransactionCommit | TransactionRollback


class RollbackReason(Enum):
    """Why a transaction discarded its staged writes."""

    BLOCK_EXCEPTION = "block_exception"
    """The transaction block raised."""
    CANCELLED = "cancelled"
    CONFLICT = "conflict"
    VALIDATION_FAILED = "validation_failed"
    PARTICIPANT_PREPARE_FAILED = "participant_prepare_failed"
    FRAMEWORK_INTEGRITY_FAILURE = "framework_integrity_failure"


@dataclass(frozen=True, slots=True)
class CommitSequence:
    """A diagnostic order within one thread, never comparable across thread runtime IDs."""

    runtime_id: uuid.UUID
    value: int


@dataclass(frozen=True, slots=True)
class ChangeReport:
    """A safe count-only projection of staged or committed changes."""

    cells: int = 0
    participants: int = 0


@dataclass(frozen=True, slots=True)
class ConflictDetail:
    """A target identifier and the versions that caused a conflict."""

    target_id: str
    expected_version: int
    actual_version: int


@dataclass(frozen=True, slots=True)
class SlotValue:
    """A state slot value that distinguishes absence from a present ``None``."""

    present: bool
    value: Any = None

    @classmethod
    def from_raw(cls, value: Any) -> SlotValue:
        return cls(value is not _MISSING, None if value is _MISSING else value)

    def raw(self) -> Any:
        return self.value if self.present else _MISSING


@dataclass(frozen=True, slots=True, init=False)
class CellTarget:
    """Refer to a reversible state slot without keeping its owner alive.

    The opaque identity remains available after collection. History can therefore
    report which target expired even when the cell and its readable address are gone.
    """

    _owner: weakref.ReferenceType[ReactiveStateOwner]
    _cell: weakref.ReferenceType[_Cell[Any]]
    name: str
    identity: str

    def __init__(self, owner: ReactiveStateOwner, name: str, cell: _Cell[Any]) -> None:
        object.__setattr__(self, "_owner", weakref.ref(owner))
        object.__setattr__(self, "_cell", weakref.ref(cell))
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "identity", cell.target_id)

    def resolve(self, expected_version: int) -> tuple[ReactiveStateOwner, _Cell[Any]]:
        """Return the live slot or report an expired conditional inverse."""
        owner = self._owner()
        cell = self._cell()
        if owner is None or cell is None:
            detail = ConflictDetail(self.identity, expected_version, -1)
            raise ReactiveConflictError(detail, f"{self.identity} no longer exists; nothing was published")
        return owner, cell

    def live_cell(self) -> _Cell[Any] | None:
        """Return the slot for non-mutating diagnostics, or ``None`` after collection."""
        return self._cell()


@dataclass(frozen=True, slots=True)
class CellPatch:
    """One state replacement with exact before/after version lineage."""

    target: CellTarget
    before: SlotValue
    after: SlotValue
    before_version: int
    after_version: int
    reversible: bool = True

    def inverse(self) -> ConditionalCellPatch:
        return ConditionalCellPatch(self.target, self.before, self.after_version, restored_version=self.before_version)


@dataclass(frozen=True, slots=True)
class ConditionalCellPatch:
    """A replacement applicable only while the target has the expected version."""

    target: CellTarget
    value: SlotValue
    expected_version: int
    restored_version: int | None = None
    """Original version of an inverse patch's value, for histories that retain earlier edits."""


@dataclass(frozen=True, slots=True)
class CellPatchSet:
    """Immutable physical changes from one committed transaction."""

    patches: tuple[CellPatch, ...] = ()

    def __iter__(self) -> Iterator[CellPatch]:
        return iter(self.patches)

    def __len__(self) -> int:
        return len(self.patches)

    def addresses(self) -> tuple[Any, ...]:
        found: list[Any] = []
        seen: set[int] = set()
        for patch in self.patches:
            cell = patch.target.live_cell()
            address = None if cell is None else cell.address
            if address is None or id(address) in seen:
                continue
            seen.add(id(address))
            found.append(address)
        return tuple(found)

    def inverse(self) -> tuple[ConditionalCellPatch, ...]:
        return tuple(patch.inverse() for patch in reversed(self.patches) if patch.reversible)


@dataclass(frozen=True, slots=True)
class TransactionContribution:
    """An identified participant contribution with a token for undo."""

    participant_id: str
    token: ChangeToken[Any]


class ChangeToken[InverseT = Any](Protocol):
    """A participant's reversible change.

    The participant defines the inverse type. History first asks plan_inverse
    whether the change can still be undone, then passes the returned inverse
    to stage_inverse inside a transaction.
    """

    __slots__ = ()

    def plan_inverse(self) -> InverseT | ConflictDetail: ...

    def stage_inverse(self, inverse: InverseT) -> None: ...


class HistoryLease(Protocol):
    """Keeps backend history alive until released; releasing twice does nothing."""

    __slots__ = ()

    def release(self) -> None: ...


@runtime_checkable
class RetainsHistory(Protocol):
    """A change whose undo needs backend history kept while an undo history holds it.

    Undo histories check change tokens and external operations for this protocol and
    release the lease when the entry leaves the history.
    """

    __slots__ = ()

    def retain(self) -> HistoryLease: ...
