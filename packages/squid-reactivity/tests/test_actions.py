"""Action outcomes, version lineage, and continuation boundaries."""

import contextvars
import logging

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from squid_reactivity import Reactive, ReactiveConflictError, computed, state, transaction
from squid_reactivity._access import _CURRENT_TRANSACTION
from squid_reactivity.diagnostics import (
    EventLedger,
    RedactionPolicy,
    TransactionResultSnapshot,
    observe_events,
)
from squid_reactivity.transactions import (
    ActorRef,
    TransactionCommit,
    TransactionContext,
    TransactionRollback,
    apply_conditional_patches,
    enlist,
    relaxed_read,
    strong_read,
)


class Preferences(Reactive):
    theme: str = state("system")
    locale: str = state("en")


class Counter(Reactive):
    value: int = state(0)


def _outside_write(preferences: Preferences, name: str, value: str) -> None:
    # Simulate another action committing without joining this test's transaction.
    outside = contextvars.copy_context()
    outside.run(_CURRENT_TRANSACTION.set, None)
    outside.run(setattr, preferences, name, value)


def test_each_action_emits_one_identified_terminal_outcome() -> None:
    ledger = EventLedger()
    with observe_events(ledger):
        preferences = Preferences()
        context = TransactionContext.create("change theme")
        with transaction(transaction_context=context):
            preferences.theme = "dark"

        assert len(ledger.results) == 1
        result = ledger.results[0]
        assert result.transaction_id == str(context.transaction_id)
        assert result.terminal == "committed"
        assert result.changes.cells == 1


def test_block_failure_emits_rollback_after_staged_state_dies() -> None:
    preferences = Preferences()
    seen: list[tuple[str, str]] = []

    with pytest.raises(RuntimeError, match="failed"), transaction() as tx:
        preferences.theme = "dark"

        def observe(rollback) -> None:
            seen.append((rollback.reason.value, preferences.theme))

        tx.after_rollback(observe)
        raise RuntimeError("failed")

    assert seen == [("block_exception", "system")]


def test_strong_read_rejects_write_skew() -> None:
    preferences = Preferences()

    with pytest.raises(ReactiveConflictError), transaction():
        with strong_read():
            assert preferences.theme == "system"
        preferences.locale = "fr"
        _outside_write(preferences, "theme", "dark")

    assert preferences.locale == "en"
    assert preferences.theme == "dark"


@settings(max_examples=30)
@given(st.integers(), st.one_of(st.none(), st.integers()))
def test_conditional_inverse_model_preserves_or_conflicts_without_clobbering(
    committed_value: int, later_value: int | None
) -> None:
    assume(later_value is None or later_value != committed_value)
    counter = Counter()
    commits: list[TransactionCommit] = []
    with transaction() as tx:
        tx.after_commit(lambda commit: commits.append(commit))
        counter.value = committed_value
    inverse = commits[0].patches.inverse()

    if later_value is not None:
        counter.value = later_value
        with pytest.raises(ReactiveConflictError), transaction():
            apply_conditional_patches(inverse)
        assert counter.value == later_value
    else:
        with transaction():
            apply_conditional_patches(inverse)
        assert counter.value == 0


def test_failed_relaxed_scope_restores_strong_reads_for_a_cached_computed() -> None:
    preferences = Preferences()

    class Banner(Reactive):
        @computed
        def theme(self) -> str:
            return preferences.theme

    banner = Banner()
    with pytest.raises(ReactiveConflictError), transaction(), strong_read():
        with pytest.raises(ValueError, match="leave scope"), relaxed_read():
            assert banner.theme == "system"
            raise ValueError("leave scope")
        assert banner.theme == "system"
        preferences.locale = "fr"
        _outside_write(preferences, "theme", "dark")


def test_hook_failure_is_isolated_from_commit(caplog: pytest.LogCaptureFixture) -> None:
    preferences = Preferences()

    def fail(commit) -> None:
        raise RuntimeError("hook failed")

    with caplog.at_level(logging.ERROR), transaction() as tx:
        tx.after_commit(fail)
        preferences.theme = "dark"

    assert preferences.theme == "dark"
    assert "continuation hook failed" in caplog.text


def test_apply_contract_failure_preserves_one_integrity_commit() -> None:
    preferences = Preferences()
    ledger = EventLedger()
    with observe_events(ledger):

        class BrokenParticipant:
            def prepare(self, view) -> None:
                return None

            def describe_change(self, prepared: None) -> None:
                return None

            def apply(self, prepared: None) -> None:
                raise RuntimeError("adapter broke its infallible apply contract")

            def abort(self, prepared: None, cause: BaseException) -> None:
                pass

            def finalize(self, prepared: None) -> None:
                pass

        with pytest.raises(RuntimeError, match="infallible apply contract"), transaction():
            preferences.theme = "dark"
            enlist(object(), BrokenParticipant)

        assert preferences.theme == "dark"
        assert len(ledger.results) == 1
        assert ledger.results[0].terminal == "committed"
        assert ledger.results[0].tags == frozenset({"framework_integrity_failure"})


def test_portable_snapshot_redacts_by_default_and_can_opt_into_safe_metadata() -> None:
    context = TransactionContext.create(
        "sensitive",
        actor=ActorRef("user", "42"),
        metadata={"tenant": "safe", "token": "secret"},
    )
    ledger = EventLedger()
    rollbacks: list[TransactionRollback] = []
    with observe_events(ledger):
        with pytest.raises(RuntimeError), transaction(transaction_context=context) as tx:
            tx.after_rollback(lambda rollback: rollbacks.append(rollback))
            raise RuntimeError("private failure message")

        snapshot = ledger.results[0]
        assert snapshot.actor == ActorRef("user", "42")
        assert snapshot.metadata == ()
        assert snapshot.exception is not None and snapshot.exception.message == "[redacted]"
        opted_in = TransactionResultSnapshot.from_result(
            rollbacks[0], RedactionPolicy(include_metadata=True, include_exception_messages=True)
        )
        assert dict(opted_in.metadata) == {"tenant": "safe", "token": "secret"}
        assert opted_in.exception is not None and opted_in.exception.message == "private failure message"
