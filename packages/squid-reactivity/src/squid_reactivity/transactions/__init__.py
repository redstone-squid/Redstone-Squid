"""Transactions, their identities, outcomes, and reversible changes.

Application code can import these names here or from squid_reactivity.
"""

from squid_reactivity._access import block_writes, relaxed_read, strong_read
from squid_reactivity._evaluation import read_only
from squid_reactivity.transactions._context import (
    ActorRef,
    Causality,
    CausalRef,
    ExceptionReport,
    TransactionContext,
    TransactionId,
    TransactionPurpose,
    TransactionRelation,
    current_causality,
)
from squid_reactivity.transactions._engine import report_undeclared_write
from squid_reactivity.transactions._participants import TransactionParticipant, TransactionView
from squid_reactivity.transactions._patches import (
    CellPatch,
    CellPatchSet,
    CellTarget,
    ConditionalCellPatch,
    SlotValue,
)
from squid_reactivity.transactions._results import (
    ChangeReport,
    ChangeToken,
    CommitSequence,
    ConflictDetail,
    HistoryLease,
    RetainsHistory,
    RollbackReason,
    TransactionCommit,
    TransactionContribution,
    TransactionResult,
    TransactionRollback,
)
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
    "Causality",
    "CellPatch",
    "CellPatchSet",
    "CellTarget",
    "ChangeReport",
    "ChangeToken",
    "CommitSequence",
    "ConditionalCellPatch",
    "ConflictDetail",
    "ExceptionReport",
    "HistoryLease",
    "RetainsHistory",
    "RollbackReason",
    "SlotValue",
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
    "TransactionView",
    "apply_conditional_patches",
    "block_writes",
    "current_causality",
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
