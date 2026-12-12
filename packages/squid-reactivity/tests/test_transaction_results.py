"""Transaction outcomes remain accessible independently of diagnostic observers."""

from typing import override

import pytest

from squid_reactivity import Reactive, ReactiveConflictError, state, transaction
from squid_reactivity.transactions import (
    ActorRef,
    ReversalPlan,
    StaleReactiveContextError,
    TransactionCommit,
    TransactionContext,
    TransactionPurpose,
    TransactionRollback,
)


class Counter(Reactive):
    value: int = state(0)


def test_nested_blocks_share_the_result_and_callbacks_see_it() -> None:
    model = Counter()
    seen: list[TransactionCommit] = []
    with transaction("increment", actor=ActorRef("user", "42")) as tx:
        assert tx.result is None
        with transaction() as nested:
            assert nested is tx
            model.value += 1

        def committed(result: TransactionCommit) -> None:
            assert tx.result is result
            seen.append(result)

        tx.after_commit(committed)
    assert tx.result is seen[0]
    assert tx.context.name == "increment"
    assert tx.context.actor == ActorRef("user", "42")
    assert len(seen[0].patches) == 1
    with pytest.raises(StaleReactiveContextError):
        tx.after_commit(seen.append)


def test_rollback_result_survives_the_original_exception_and_can_start_recovery() -> None:
    model = Counter()
    seen: list[TransactionRollback] = []
    with pytest.raises(ValueError, match="failed"), transaction("edit") as tx:
        tx.after_rollback(seen.append)
        model.value = 3
        raise ValueError("failed")
    assert tx.result is seen[0]
    assert model.value == 0
    with transaction("recover", caused_by=tx.context, kind=TransactionPurpose.RECOVERY) as recovery:
        model.value = 4
    assert recovery.context.transaction_id != tx.context.transaction_id
    assert recovery.context.cause == tx.context.causal_ref()
    assert recovery.context.root_transaction_id == tx.context.root_transaction_id


def test_rollback_notifies_each_owner_once_and_preserves_the_original_error() -> None:
    calls: list[str] = []

    class FailingOwner(Reactive):
        first: int = state(0)
        second: int = state(0)

        @override
        def on_state_rollback(self) -> None:
            calls.append("rollback")
            raise RuntimeError("cleanup failed")

    model = FailingOwner()
    with pytest.raises(ValueError, match="handler failed"), transaction() as tx:
        model.first = 1
        model.second = 2
        raise ValueError("handler failed")
    assert calls == ["rollback"]
    assert (model.first, model.second) == (0, 0)
    assert isinstance(tx.result, TransactionRollback)
    assert len(tx.result.cleanup_errors) == 1


def test_reversal_rebases_only_the_restored_version_and_can_itself_be_reversed() -> None:
    model = Counter()
    with transaction() as first:
        model.value = 1
    with transaction() as second:
        model.value = 2
    assert isinstance(first.result, TransactionCommit)
    assert isinstance(second.result, TransactionCommit)
    earlier = ReversalPlan.from_commit(first.result)
    latest = ReversalPlan.from_commit(second.result)
    with pytest.raises(ReactiveConflictError):
        earlier.apply(transaction_context=TransactionContext.create("out of order"))
    result = latest.apply(transaction_context=TransactionContext.create("undo second"))
    assert model.value == 1
    with pytest.raises(ReactiveConflictError):
        earlier.apply(transaction_context=TransactionContext.create("stale"))
    restored = result.rebase(earlier).apply(transaction_context=TransactionContext.create("undo first"))
    assert model.value == 0
    reapplied = restored.inverse.apply(transaction_context=TransactionContext.create("redo first"))
    reapplied.rebase(result.inverse).apply(transaction_context=TransactionContext.create("redo second"))
    assert model.value == 2
