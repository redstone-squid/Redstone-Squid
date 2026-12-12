"""Both action modes share terminal-state and cleanup guarantees."""

import asyncio
from contextvars import Context, copy_context
from typing import override
from unittest.mock import patch

import pytest

from squid_reactivity import Reactive, state, transaction
from squid_reactivity.diagnostics import EventLedger, observe_events
from squid_reactivity.transactions import (
    FrameworkIntegrityError,
    StaleReactiveContextError,
    TransactionCommit,
    TransactionResult,
    TransactionRollback,
    readonly_transaction,
)
from squid_reactivity.transactions._engine import _TransactionEngine
from squid_reactivity.transactions._participants import _Participants


@pytest.mark.parametrize("readonly", [False, True])
@pytest.mark.parametrize("method", ["check_preconditions", "publish"])
def test_cancellation_before_publication_rolls_back_once(readonly: bool, method: str) -> None:
    class Model(Reactive):
        value: int = state(0)

    model = Model()
    ledger = EventLedger()
    scope = readonly_transaction if readonly else transaction
    with (
        observe_events(ledger),
        patch.object(_TransactionEngine, method, side_effect=asyncio.CancelledError),
        pytest.raises(asyncio.CancelledError),
        scope() as tx,
    ):
        if not readonly:
            model.value = 1

    assert model.value == 0
    assert isinstance(tx.result, TransactionRollback)
    assert len(ledger.results) == 1
    assert ledger.results[0].terminal == "rolled_back"
    assert ledger.results[0].reason == "cancelled"


@pytest.mark.parametrize("readonly", [False, True])
def test_cancellation_during_notifications_preserves_the_commit_result(readonly: bool) -> None:
    seen: list[TransactionResult] = []
    scope = readonly_transaction if readonly else transaction
    with (
        patch.object(_TransactionEngine, "finalize_commit", side_effect=asyncio.CancelledError),
        pytest.raises(asyncio.CancelledError),
        scope() as tx,
    ):
        tx.after_result(seen.append)
    assert isinstance(tx.result, TransactionCommit)
    assert seen == [tx.result]


@pytest.mark.parametrize("readonly", [False, True])
def test_failure_after_publication_is_a_damaged_commit_in_either_mode(readonly: bool) -> None:
    scope = readonly_transaction if readonly else transaction
    with (
        patch.object(_Participants, "apply", side_effect=RuntimeError("publication failed")),
        pytest.raises(FrameworkIntegrityError),
        scope() as tx,
    ):
        pass
    assert isinstance(tx.result, TransactionCommit)
    assert "framework_integrity_failure" in tx.result.tags


@pytest.mark.parametrize("readonly", [False, True])
def test_body_failure_exposes_rollback_and_delivers_callbacks_once(readonly: bool) -> None:
    seen: list[TransactionResult] = []
    scope = readonly_transaction if readonly else transaction
    with pytest.raises(ValueError, match="body failed"), scope() as tx:
        tx.after_result(seen.append)
        raise ValueError("body failed")
    assert isinstance(tx.result, TransactionRollback)
    assert seen == [tx.result]
    with transaction() as recovery:
        pass
    assert isinstance(recovery.result, TransactionCommit)


def test_inherited_transaction_is_closed_before_owner_notifications() -> None:
    inherited = Context()

    class Model(Reactive):
        value: int = state(0)

        @override
        def on_state_commit(self, names: frozenset[str]) -> None:
            with pytest.raises(StaleReactiveContextError):
                inherited.run(setattr, self, "value", 2)

    model = Model()
    with transaction():
        model.value = 1
        inherited = copy_context()
    assert model.value == 1


def test_owner_notifications_group_fields_by_identity_and_preserve_order() -> None:
    commits: list[tuple[str, frozenset[str]]] = []
    rollbacks: list[str] = []

    class Model(Reactive):
        first: int = state(0)
        second: int = state(0)

        def __init__(self, label: str) -> None:
            self.label = label

        @override
        def __eq__(self, other: object) -> bool:
            # Equal, unhashable owners must still receive separate notifications.
            return isinstance(other, Model)

        @override
        def on_state_commit(self, names: frozenset[str]) -> None:
            commits.append((self.label, names))

        @override
        def on_state_rollback(self) -> None:
            rollbacks.append(self.label)

    left, right = Model("left"), Model("right")
    assert left == right
    with pytest.raises(TypeError):
        hash(left)

    with transaction():
        right.first = 1
        left.second = 2
        right.second = 3
        right.first = 4
    assert commits == [
        ("right", frozenset({"first", "second"})),
        ("left", frozenset({"second"})),
    ]
    assert not rollbacks

    with pytest.raises(ValueError, match="discard"), transaction():
        right.first = 5
        left.second = 6
        right.second = 7
        right.first = 8
        raise ValueError("discard")
    assert rollbacks == ["left", "right"]
    assert len(commits) == 2
    assert (right.first, right.second, left.second) == (4, 3, 2)
