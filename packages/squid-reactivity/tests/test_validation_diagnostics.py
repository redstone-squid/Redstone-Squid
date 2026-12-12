"""Report effective validation conditions without running sinks during commit."""

import gc
import weakref
from contextvars import Context

import pytest

from squid_reactivity import Reactive, ReactiveConflictError, state, transaction
from squid_reactivity.diagnostics import (
    CausalEventSnapshot,
    EventLedger,
    TransactionResultSnapshot,
    copy_event_observers,
    emit_causal_event,
    observe_events,
)
from squid_reactivity.transactions import (
    ConditionalCellPatch,
    SlotValue,
    TransactionCommit,
    apply_conditional_patches,
    relaxed_read,
    strong_read,
)


class Model(Reactive):
    value: int = state(0)
    other: int = state(0)


def test_validation_is_opt_in_per_sink_and_contains_no_live_owners() -> None:
    normal, detailed = EventLedger(), EventLedger()
    model = Model()
    reference = weakref.ref(model)
    with observe_events(normal), observe_events(detailed, include_validation=True), transaction() as tx:
        model.value += 1
    assert normal.results[0].validation is None
    (snapshot,) = detailed.results
    assert detailed.events == (snapshot,)
    assert snapshot.validation is not None
    (condition,) = snapshot.validation.preconditions
    assert snapshot.transaction_id == str(tx.context.transaction_id)
    assert condition.origin == "read_write"
    assert condition.expected_version == condition.actual_version == 0
    assert isinstance(tx.result, TransactionCommit)
    assert snapshot.validation.timestamp <= tx.result.committed_at
    with observe_events(normal):
        emit_causal_event(snapshot)
    assert normal.results[-1].validation is None
    del tx, model
    gc.collect()
    assert reference() is None


def test_origins_follow_effective_precedence_and_first_strong_read_version() -> None:
    model = Model()
    with transaction() as seed:
        model.value = 1
    assert isinstance(seed.result, TransactionCommit)
    target = next(iter(seed.result.patches)).target
    ledger = EventLedger()
    with observe_events(ledger, include_validation=True), transaction():
        _ = model.value  # Ordinary read sees version 1.
        Context().run(setattr, model, "value", 2)
        with strong_read():
            _ = model.value  # Strong read replaces the required version with 2.
        model.value = 3
    validation = ledger.results[0].validation
    assert validation is not None
    (condition,) = validation.preconditions
    assert condition.origin == "strong_read"
    assert condition.expected_version == condition.actual_version == 2

    with observe_events(ledger, include_validation=True), transaction():
        with strong_read():
            _ = model.value
        apply_conditional_patches((ConditionalCellPatch(target, SlotValue(present=True, value=4), 3),))
    validation = ledger.results[1].validation
    assert validation is not None
    (condition,) = validation.preconditions
    assert condition.origin == "explicit"
    assert condition.expected_version == condition.actual_version == 3


def test_unchecked_reads_are_excluded_and_empty_transactions_have_no_conditions() -> None:
    model = Model()
    ledger = EventLedger()
    with observe_events(ledger, include_validation=True):
        with transaction(), strong_read():
            with relaxed_read():
                _ = model.value
            model.value = 1
        with transaction():
            _ = model.value  # Not written: this ordinary read imposes no condition.
            model.other = 1  # Blind write.
        with transaction(), strong_read():
            _ = model.value  # No writes or participants: validation does not apply.
    for result in ledger.results:
        assert result.validation is not None
        assert result.validation.preconditions == ()


def test_conflict_reports_versions_at_validation_and_does_not_publish() -> None:
    model = Model()
    ledger = EventLedger()
    with observe_events(ledger, include_validation=True), pytest.raises(ReactiveConflictError), transaction():
        model.value += 1
        Context().run(setattr, model, "value", 10)
    validation = ledger.results[0].validation
    assert validation is not None
    (condition,) = validation.preconditions
    assert (condition.expected_version, condition.actual_version) == (0, 1)
    assert model.value == 10
    assert ledger.results[0].reason == "conflict"


def test_body_failure_has_no_validation() -> None:
    ledger = EventLedger()
    with observe_events(ledger, include_validation=True), pytest.raises(ValueError), transaction():
        raise ValueError("before validation")
    assert ledger.results[0].validation is None


def test_copied_observers_fall_back_to_the_outer_registration_when_the_inner_expires() -> None:
    ledger, other = EventLedger(), EventLedger()

    def commit(name: str) -> None:
        with transaction(name):
            pass

    with observe_events(ledger, include_validation=True), observe_events(other, include_validation=True):
        with observe_events(ledger):
            worker = copy_event_observers(Context())
            worker.run(commit, "inner")
        worker.run(commit, "outer")
    worker.run(commit, "expired")

    assert [result.name for result in ledger.results] == ["inner", "outer"]
    inner, outer = ledger.results
    assert inner.validation is None
    assert outer.validation is not None
    assert [event.transaction_id for event in other.results] == [inner.transaction_id, outer.transaction_id]
    assert all(event.validation is not None for event in other.results)


def test_failing_validation_sink_sees_the_published_value_and_cannot_undo_commit() -> None:
    published: list[int] = []

    class Sink:
        def accept(self, result: CausalEventSnapshot) -> None:
            if isinstance(result, TransactionResultSnapshot) and result.validation is not None:
                published.append(model.value)
                raise RuntimeError("diagnostic failure")

    model = Model()
    with observe_events(Sink(), include_validation=True), transaction() as tx:
        model.value = 2
    assert isinstance(tx.result, TransactionCommit)
    assert published == [2]
