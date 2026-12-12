"""Exercise transaction conflicts and failures without relying on task timing."""

from contextvars import Context
from typing import override

import pytest

from squid_reactivity import Reactive, ReactiveConflictError, state, transaction
from squid_reactivity.diagnostics import EventLedger, observe_events
from squid_reactivity.transactions import (
    FrameworkIntegrityError,
    TransactionCommit,
    TransactionParticipant,
    enlist,
    strong_read,
)


class Model(Reactive):
    source: str = state("A")
    result: str = state("")


@pytest.mark.parametrize("restore", [False, True])
def test_strong_read_rejects_a_competing_write_even_if_the_value_is_restored(restore: bool) -> None:
    model = Model()
    writer = Context()
    with pytest.raises(ReactiveConflictError, match=r"\.source changed"), transaction(), strong_read():
        model.result = model.source.lower()
        writer.run(setattr, model, "source", "B")
        if restore:
            writer.run(setattr, model, "source", "A")

    assert model.source == ("A" if restore else "B")
    assert model.result == ""


def test_failed_preparation_aborts_once() -> None:
    ledger = EventLedger()
    with observe_events(ledger):
        calls: list[str] = []

        class Participant:
            def prepare(self, view) -> None:
                calls.append("prepare")
                raise RuntimeError("prepare rejected")

            def describe_change(self, prepared: None) -> None:
                return None

            def apply(self, prepared: None) -> None:
                raise AssertionError("unreachable")

            def abort(self, prepared: None, cause: BaseException) -> None:
                calls.append("abort")

            def finalize(self, prepared: None) -> None:
                raise AssertionError("unreachable")

        with pytest.raises(RuntimeError, match="prepare rejected"), transaction():
            enlist(object(), Participant)

        assert calls == ["prepare", "abort"]
        assert len(ledger.results) == 1
        assert ledger.results[0].reason == "participant_prepare_failed"


def test_failing_commit_hook_does_not_skip_later_hooks() -> None:
    seen: list[TransactionCommit] = []

    def fail(commit: TransactionCommit) -> None:
        raise RuntimeError("hook")

    with transaction() as tx:
        tx.after_commit(fail)
        tx.after_commit(seen.append)
    assert seen == [tx.result]


def test_empty_commit_is_recorded_once() -> None:
    ledger = EventLedger()
    with observe_events(ledger), transaction():
        pass
    assert len(ledger.results) == 1
    assert ledger.results[0].terminal == "committed"
    assert ledger.results[0].changes.cells == 0


def test_failed_apply_preserves_published_cells_and_records_one_damaged_commit() -> None:
    model = Model()
    ledger = EventLedger()
    with observe_events(ledger):

        class BrokenParticipant:
            def prepare(self, view) -> None:
                return None

            def describe_change(self, prepared: None) -> None:
                return None

            def apply(self, prepared: None) -> None:
                raise RuntimeError("integrity failure")

            def abort(self, prepared: None, cause: BaseException) -> None:
                pass

            def finalize(self, prepared: None) -> None:
                pass

        with pytest.raises(FrameworkIntegrityError, match="integrity failure"), transaction() as tx:
            model.result = "published"
            enlist(object(), BrokenParticipant)

    assert model.result == "published"
    assert isinstance(tx.result, TransactionCommit)
    assert len(ledger.results) == 1
    assert ledger.results[0].terminal == "committed"
    assert ledger.results[0].tags == tx.result.tags == frozenset({"framework_integrity_failure"})


def test_change_description_failure_aborts_with_the_prepared_value() -> None:
    prepared_value = object()
    aborted: list[object | None] = []
    ledger = EventLedger()
    with observe_events(ledger):

        class Participant(TransactionParticipant[object]):
            @override
            def prepare(self, view) -> object:
                return prepared_value

            @override
            def describe_change(self, prepared: object) -> None:
                assert prepared is prepared_value
                raise RuntimeError("cannot describe change")

            @override
            def apply(self, prepared: object) -> None:
                raise AssertionError("unreachable")

            @override
            def abort(self, prepared: object | None, cause: BaseException) -> None:
                aborted.append(prepared)

            @override
            def finalize(self, prepared: object) -> None:
                raise AssertionError("unreachable")

        with pytest.raises(RuntimeError, match="describe change"), transaction():
            enlist(object(), Participant)

        assert aborted == [prepared_value]
        assert len(ledger.results) == 1
        assert ledger.results[0].reason == "participant_prepare_failed"


def test_partial_preparation_unwinds_each_registration_with_its_own_result() -> None:
    aborted: list[int | None] = []

    class Participant(TransactionParticipant[int]):
        calls = 0

        @override
        def prepare(self, view) -> int:
            self.calls += 1
            if self.calls == 3:
                raise RuntimeError("prepare rejected")
            return self.calls

        @override
        def describe_change(self, prepared: int) -> None:
            raise AssertionError("unreachable")

        @override
        def apply(self, prepared: int) -> None:
            raise AssertionError("unreachable")

        @override
        def finalize(self, prepared: int) -> None:
            raise AssertionError("unreachable")

        @override
        def abort(self, prepared: int | None, cause: BaseException) -> None:
            aborted.append(prepared)

    participant = Participant()
    with pytest.raises(RuntimeError, match="prepare rejected"), transaction():
        for key in range(4):
            enlist(key, lambda: participant)

    assert aborted == [None, None, 2, 1]
