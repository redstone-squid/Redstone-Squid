"""Stage related changes and publish them together.

Start in _scope.transaction(). Nested blocks share the outer Transaction
handle, where callers register callbacks and find the eventual result.
TransactionContext (_context) identifies the work and what caused it.
_TransactionEngine (_engine) owns the pending changes for the outer block.

Follow _TransactionEngine.run() through a successful commit.

    prepare             Check versions and prepare participants (_participants).
    publish             Install the cell patches.
    participants.apply  Install changes managed outside the cells.
    finalize_commit     Owners and participants notify subscribers.
    _deliver_result     Set the result, emit diagnostics and run result callbacks.

The thread queue runs effects and change listeners once delivery finishes.
Callbacks inherit the transaction's origin and open a new transaction to write.

A failure in the body or preparation discards staged changes. Both outcomes
are defined in _results. ReversalPlan (_reversal) uses a commit's cell
patches and participant contributions to undo it in a fresh transaction.
"""

from squid_reactivity._access import block_writes, relaxed_read, strong_read
from squid_reactivity._cells import VersionSource
from squid_reactivity._errors import (
    FrameworkIntegrityError,
    FreshTransactionError,
    StaleReactiveContextError,
    TransactionValidationError,
    UndeclaredStateError,
)
from squid_reactivity._tracking import read_only
from squid_reactivity.transactions._context import (
    ActorRef,
    CausalRef,
    ExceptionReport,
    Origin,
    TransactionContext,
    TransactionId,
    TransactionPurpose,
    TransactionRelation,
    current_origin,
)
from squid_reactivity.transactions._engine import report_undeclared_write
from squid_reactivity.transactions._participants import TransactionParticipant, TransactionView
from squid_reactivity.transactions._results import (
    CellPatch,
    CellPatchSet,
    CellTarget,
    ChangeReport,
    ChangeToken,
    CommitSequence,
    ConditionalCellPatch,
    ConflictDetail,
    HistoryLease,
    RetainsHistory,
    RollbackReason,
    SlotValue,
    TransactionCommit,
    TransactionContribution,
    TransactionResult,
    TransactionRollback,
)
from squid_reactivity.transactions._reversal import ReversalPlan, ReversalResult
from squid_reactivity.transactions._scope import (
    Transaction,
    apply_conditional_patches,
    current_transaction,
    enlist,
    fresh_transaction,
    readonly_transaction,
    transaction,
    transaction_participant,
)

__all__ = [
    "ActorRef",
    "CausalRef",
    "CellPatch",
    "CellPatchSet",
    "CellTarget",
    "ChangeReport",
    "ChangeToken",
    "CommitSequence",
    "ConditionalCellPatch",
    "ConflictDetail",
    "ExceptionReport",
    "FrameworkIntegrityError",
    "FreshTransactionError",
    "HistoryLease",
    "Origin",
    "RetainsHistory",
    "ReversalPlan",
    "ReversalResult",
    "RollbackReason",
    "SlotValue",
    "StaleReactiveContextError",
    "Transaction",
    "TransactionCommit",
    "TransactionContext",
    "TransactionContribution",
    "TransactionId",
    "TransactionParticipant",
    "TransactionPurpose",
    "TransactionRelation",
    "TransactionResult",
    "TransactionRollback",
    "TransactionValidationError",
    "TransactionView",
    "UndeclaredStateError",
    "VersionSource",
    "apply_conditional_patches",
    "block_writes",
    "current_origin",
    "current_transaction",
    "enlist",
    "fresh_transaction",
    "read_only",
    "readonly_transaction",
    "relaxed_read",
    "report_undeclared_write",
    "strong_read",
    "transaction",
    "transaction_participant",
]
