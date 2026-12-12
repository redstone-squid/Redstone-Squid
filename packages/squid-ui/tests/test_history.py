"""Commit-ledger history and version-conditional undo/redo."""

import gc
import json
import uuid
import weakref
from datetime import UTC, datetime
from typing import override

import anyio
import pytest

from squid_reactivity import EventLedger, ReactiveWriteError, observe_events, transaction
from squid_reactivity.diagnostics import OperationEventSnapshot
from squid_reactivity.inspection import inspect_cells
from squid_reactivity.operations import OperationContext
from squid_reactivity.transactions import TransactionContribution, enlist, readonly_transaction
from squid_ui import Component, Reactive, state
from squid_ui.authoring.semantic import Action
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.runtime import (
    CompensatedReversal,
    CompensationClaim,
    CompensationIntent,
    CompensationRecordCodec,
    CompensationRetryPolicy,
    CompensationSpec,
    CompensationStatus,
    ComponentRuntime,
    History,
    HistoryEntryState,
    HistoryError,
    HistoryResultStatus,
    MemoryCompensationOutbox,
    StateReversal,
    history,
    history_actions,
)


class Workspace(Reactive):
    selected: int | None = state(None)
    filters: tuple[str, ...] = state(())


class Panel(Component[DiscordTarget]):
    history = history(limit=3)
    page: int = state(1)
    open: bool = state(False)

    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace

    @override
    def render(self):
        return Text(str(self.page))


class UnassignedPanel(Component[DiscordTarget]):
    """Leave a defaulted cell unmaterialized until the recorded action first writes it.

    Undo can then restore absence. A declaration without a default would instead have
    to be assigned during construction and could not exercise this case.
    """

    history = history()
    value: int = state(0)

    @override
    def render(self):
        return Text("unassigned")


def panel() -> tuple[Panel, Workspace]:
    workspace = Workspace()
    subject = Panel(workspace)
    ComponentRuntime(subject)
    return subject, workspace


def controls(stack: History) -> tuple[Action, Action]:
    undo, redo = history_actions(stack).controls
    assert isinstance(undo, Action)
    assert isinstance(redo, Action)
    return undo, redo


async def test_nonhistorical_cells_still_commit_and_roll_back() -> None:
    subject, workspace = panel()
    initial_selection = workspace.selected
    subject._state_descriptors["page"].cell(subject).reversible = False
    with transaction() as tx:
        subject.history.record(tx, "select")
        subject.page = 2
        workspace.selected = 7
    assert (await subject.history.undo()).applied
    assert workspace.selected == initial_selection
    assert subject.page == 2
    with pytest.raises(ValueError), transaction():
        subject.page = 3
        raise ValueError
    assert subject.page == 2


def test_history_omits_nonhistorical_only_actions() -> None:
    subject, _ = panel()
    subject._state_descriptors["page"].cell(subject).reversible = False
    with transaction() as tx:
        subject.history.record(tx, "browse")
        subject.page = 2
    assert not subject.history.can_undo


def test_opaque_mutation_does_not_claim_a_reversible_patch() -> None:
    class Values:
        def __init__(self) -> None:
            self.items: list[int] = []

    class Draft(Reactive):
        values: Values = state(factory=Values, opaque=True)

    draft = Draft()
    values = draft.values
    stack = History()
    with transaction() as tx:
        stack.record(tx, "mutate")
        values.items.append(1)
        draft.mutated(values)
    assert not stack.can_undo
    assert values.items == [1]


def test_record_requires_an_active_handle_and_rejects_old_inverse_shape() -> None:
    subject, _ = panel()
    with transaction() as completed:
        pass
    with pytest.raises(RuntimeError, match="inside their transaction"):
        subject.history.record(completed, "nothing")
    with transaction() as tx, pytest.raises(TypeError):
        subject.history.record(tx, "old", undo=lambda: None)  # type: ignore[call-arg]


def test_one_entry_captures_the_whole_committed_action() -> None:
    subject, workspace = panel()
    with transaction() as tx:
        subject.history.record(tx, "select")
        subject.open = True
        workspace.selected = 7

    entry = subject.history.entries[0]
    assert isinstance(entry.reversal, StateReversal)
    assert len(entry.reversal.undo_plan.cells) == 2
    assert entry.state is HistoryEntryState.READY


def test_one_history_may_only_record_once_per_action() -> None:
    subject, _ = panel()
    with transaction() as tx:
        subject.history.record(tx, "first")
        with pytest.raises(HistoryError, match="already used"):
            subject.history.record(tx, "second")


async def test_undo_preserves_unrelated_later_work() -> None:
    subject, workspace = panel()
    initial_selection = workspace.selected
    with transaction() as tx:
        subject.history.record(tx, "select")
        workspace.selected = 7
    with transaction():
        subject.page = 4

    result = await subject.history.undo()

    assert result.status is HistoryResultStatus.APPLIED
    assert workspace.selected == initial_selection
    assert subject.page == 4
    assert subject.history.can_redo


async def test_mounted_handler_envelope_starts_a_fresh_undo_action() -> None:
    subject, _ = panel()
    with transaction() as tx:
        subject.history.record(tx, "page")
        subject.page = 4

    with transaction():
        result = await subject.history.undo()

    assert result.applied
    assert subject.page == 1


async def test_fresh_undo_is_rejected_after_outer_handler_staged_work() -> None:
    subject, _ = panel()
    with transaction() as tx:
        subject.history.record(tx, "page")
        subject.page = 4

    with pytest.raises(RuntimeError, match="staged changes"), transaction():
        subject.open = True
        await subject.history.undo()

    assert subject.page == 4
    assert not subject.open
    # A rejected admission started no inverse, so the entry is still undoable.
    assert subject.history.entries[0].state is HistoryEntryState.READY
    assert subject.history.can_undo

    result = await subject.history.undo()

    assert result.applied
    assert subject.page == 1


async def test_fresh_redo_is_rejected_after_outer_handler_staged_work() -> None:
    subject, _ = panel()
    with transaction() as tx:
        subject.history.record(tx, "page")
        subject.page = 4
    assert (await subject.history.undo()).applied

    with pytest.raises(RuntimeError, match="staged changes"), transaction():
        subject.open = True
        await subject.history.redo()

    assert subject.page == 1
    assert not subject.open
    assert subject.history.redoable[0].state is HistoryEntryState.UNDONE
    assert subject.history.can_redo

    result = await subject.history.redo()

    assert result.applied
    assert subject.page == 4


async def test_later_same_target_write_conflicts_without_clobbering() -> None:
    subject, workspace = panel()
    with transaction() as tx:
        subject.history.record(tx, "select")
        workspace.selected = 7
    with transaction():
        workspace.selected = 9

    result = await subject.history.undo()

    assert result.status is HistoryResultStatus.CONFLICT
    assert workspace.selected == 9
    assert subject.history.entries[0].state is HistoryEntryState.CONFLICTED
    assert subject.history.delete_conflicted() is not None
    assert not subject.history.can_undo


async def test_component_state_undo_checks_intervening_writes() -> None:
    subject, _ = panel()
    with transaction() as tx:
        subject.history.record(tx, "page")
        subject.page = 4
    with transaction():
        subject.page = 8

    result = await subject.history.undo()

    assert result.status is HistoryResultStatus.CONFLICT
    assert subject.page == 8


async def test_model_state_undo_checks_intervening_writes() -> None:
    subject, workspace = panel()
    with transaction() as tx:
        subject.history.record(tx, "select")
        workspace.selected = 7
    with transaction():
        workspace.selected = 9

    result = await subject.history.undo()

    assert result.status is HistoryResultStatus.CONFLICT
    assert workspace.selected == 9


async def test_mixed_inverse_is_all_or_nothing() -> None:
    subject, workspace = panel()
    with transaction() as tx:
        subject.history.record(tx, "open selection")
        subject.open = True
        workspace.selected = 7
    with transaction():
        workspace.selected = 9

    result = await subject.history.undo()

    assert result.status is HistoryResultStatus.CONFLICT
    assert subject.open
    assert workspace.selected == 9


async def test_shared_targets_follow_undo_and_redo_across_unrelated_entries() -> None:
    subject, workspace = panel()
    with transaction() as tx:
        subject.history.record(tx, "open page")
        subject.page = 2
        workspace.selected = 10
    first = subject.history.entries[-1].original_transaction_id
    with transaction() as tx:
        subject.history.record(tx, "open panel")
        subject.open = True
    with transaction() as tx:
        subject.history.record(tx, "switch page")
        subject.page = 3
        workspace.selected = 20

    assert (await subject.history.undo()).applied
    assert (subject.page, workspace.selected) == (2, 10)
    assert (await subject.history.undo(first)).applied
    assert (subject.page, workspace.selected) == (1, None)
    assert subject.open
    assert (await subject.history.redo()).applied
    assert (subject.page, workspace.selected) == (2, 10)
    assert (await subject.history.redo()).applied
    assert (subject.page, workspace.selected) == (3, 20)

    for _ in range(3):
        assert (await subject.history.undo()).applied
    assert (subject.page, workspace.selected, subject.open) == (1, None, False)


async def test_restoring_an_external_rewrite_cannot_revalidate_an_older_edit() -> None:
    subject, workspace = panel()
    with transaction() as tx:
        subject.history.record(tx, "first")
        subject.page = 2
        workspace.selected = 10
    with transaction():
        workspace.selected = 11
        workspace.selected = 10
    with transaction() as tx:
        subject.history.record(tx, "second")
        subject.page = 3
        workspace.selected = 20

    assert (await subject.history.undo()).applied
    assert (await subject.history.undo()).status is HistoryResultStatus.CONFLICT
    assert (subject.page, workspace.selected) == (2, 10)
    assert (await subject.history.redo()).applied
    assert (subject.page, workspace.selected) == (3, 20)


async def test_external_same_value_write_invalidates_a_rebased_redo() -> None:
    subject, _ = panel()
    for page in (2, 3):
        with transaction() as tx:
            subject.history.record(tx, "change page")
            subject.page = page
    assert (await subject.history.undo()).applied
    assert (await subject.history.undo()).applied
    assert (await subject.history.redo()).applied
    with transaction():
        subject.page = 4
        subject.page = 2
    assert (await subject.history.redo()).status is HistoryResultStatus.CONFLICT
    assert subject.page == 2


async def test_redo_is_based_on_the_actual_undo_commit() -> None:
    subject, _ = panel()
    with transaction() as tx:
        subject.history.record(tx, "page")
        subject.page = 4

    undo = await subject.history.undo()
    assert undo.applied
    assert subject.page == 1
    redo = await subject.history.redo()
    assert redo.applied
    assert subject.page == 4
    again = await subject.history.undo()
    assert again.applied
    assert subject.page == 1


async def test_intervening_write_makes_redo_conflict() -> None:
    subject, _ = panel()
    with transaction() as tx:
        subject.history.record(tx, "page")
        subject.page = 4
    assert (await subject.history.undo()).applied
    with transaction():
        subject.page = 8

    result = await subject.history.redo()

    assert result.status is HistoryResultStatus.CONFLICT
    assert subject.page == 8


async def test_absent_slot_keeps_lineage_across_undo_and_reassignment() -> None:
    subject = UnassignedPanel()
    ComponentRuntime(subject)
    # Reading the default here would materialize the cell and lose the absent-slot case.
    with transaction() as tx:
        subject.history.record(tx, "assign")
        subject.value = 7
    with transaction():
        subject.value = 9

    result = await subject.history.undo()

    assert result.status is HistoryResultStatus.CONFLICT
    assert subject.value == 9


async def test_absent_slot_undo_and_redo_use_fresh_versions() -> None:
    subject = UnassignedPanel()
    ComponentRuntime(subject)
    with transaction() as tx:
        subject.history.record(tx, "assign")
        subject.value = 7

    assert (await subject.history.undo()).applied
    assert not inspect_cells(subject)["value"].assigned, "back to holding no value of its own"
    assert subject.value == 0, "so the declared default is what reads"
    assert (await subject.history.redo()).applied
    assert subject.value == 7


async def test_selective_targeting_uses_action_identity() -> None:
    subject, workspace = panel()
    with transaction() as tx:
        subject.history.record(tx, "page")
        subject.page = 2
    first_id = subject.history.entries[-1].original_transaction_id
    with transaction() as tx:
        subject.history.record(tx, "select")
        workspace.selected = 7

    result = await subject.history.undo(first_id)

    assert result.applied
    assert subject.page == 1
    assert workspace.selected == 7


def test_limit_snapshot_and_controls_follow_retained_entries() -> None:
    subject, _ = panel()
    for page in range(2, 7):
        with transaction() as tx:
            subject.history.record(tx, f"page {page}")
            subject.page = page

    assert [entry.label for entry in subject.history.entries] == ["page 4", "page 5", "page 6"]
    snapshot = subject.history.snapshot("history")
    assert snapshot.undo[-1].state == "ready"
    undo, redo = controls(subject.history)
    assert (undo.available, redo.available) == (True, False)


@pytest.mark.parametrize("fail_during_staging", [False, True])
async def test_participant_failure_returns_failed_without_partial_inverse(fail_during_staging: bool) -> None:
    class BadToken:
        def plan_inverse(self) -> None:
            if not fail_during_staging:
                raise RuntimeError("backend unavailable")

        def stage_inverse(self, inverse: None) -> None:
            raise RuntimeError("failed after cell inverse was staged")

    class Participant:
        def prepare(self, view) -> None:
            return None

        def describe_change(self, prepared: None) -> TransactionContribution:
            return TransactionContribution("bad", BadToken())

        def apply(self, prepared: None) -> None:
            pass

        def abort(self, prepared: None, cause: BaseException) -> None:
            pass

        def finalize(self, prepared: None) -> None:
            pass

    subject, _ = panel()
    with transaction() as tx:
        subject.history.record(tx, "page")
        subject.page = 4
        enlist(object(), Participant)

    result = await subject.history.undo()

    assert result.status is HistoryResultStatus.FAILED
    assert subject.page == 4
    assert isinstance(result.error, RuntimeError)


def test_retained_history_does_not_pin_its_component_owner_graph() -> None:
    subject, workspace = panel()
    with transaction() as tx:
        subject.history.record(tx, "page")
        subject.page = 2
        workspace.selected = 7
    owner_ref = weakref.ref(subject)
    history_ref = weakref.ref(subject.history)

    del subject
    gc.collect()

    assert owner_ref() is None
    assert history_ref() is None


async def test_failed_compensation_is_truthful_and_retry_gets_new_execution() -> None:
    subject, _ = panel()
    calls: list[str] = []

    async def compensate(key: str) -> None:
        calls.append(key)
        if len(calls) == 1:
            raise RuntimeError("service unavailable")

    with transaction() as tx:
        subject.history.record(
            tx,
            "page",
            compensate=CompensationSpec(compensate, lambda commit: f"undo:{commit.context.transaction_id}"),
        )
        subject.page = 4

    failed = await subject.history.undo()
    assert failed.entry is not None
    reversal = failed.entry.reversal
    assert isinstance(reversal, CompensatedReversal)
    first_execution = reversal.execution
    assert failed.status is HistoryResultStatus.FAILED
    assert first_execution is not None and first_execution.status is CompensationStatus.FAILED
    retried = await subject.history.undo()
    assert retried.entry is not None and reversal.execution is not None
    assert retried.applied
    assert reversal.execution.execution_id != first_execution.execution_id
    assert calls == [calls[0], calls[0]]


async def test_external_success_then_local_conflict_needs_reconciliation_without_duplicate_retry() -> None:
    subject, _ = panel()
    calls: list[str] = []

    async def compensate(key: str) -> None:
        calls.append(key)

    with transaction() as tx:
        subject.history.record(
            tx,
            "page",
            compensate=CompensationSpec(compensate, lambda commit: f"undo:{commit.context.transaction_id}"),
        )
        subject.page = 4
    with transaction():
        subject.page = 8

    result = await subject.history.undo()
    retry = await subject.history.undo()

    assert result.status is HistoryResultStatus.NEEDS_RECONCILIATION
    assert result.entry is not None
    assert result.entry.state is HistoryEntryState.NEEDS_RECONCILIATION
    assert retry.status is HistoryResultStatus.NEEDS_RECONCILIATION
    assert len(calls) == 1
    assert subject.page == 8


async def test_compensation_intent_and_local_inverse_are_causal_actions() -> None:
    subject, _ = panel()
    ledger = EventLedger()
    with observe_events(ledger):

        async def compensate(key: str) -> None:
            pass

        with transaction() as tx:
            subject.history.record(tx, "page", compensate=CompensationSpec(compensate, lambda commit: "page"))
            subject.page = 4
        original = ledger.results[-1]

        result = await subject.history.undo()

        assert result.applied
        descendants = [
            result for result in ledger.results if result.root_transaction_id == original.root_transaction_id
        ]
        assert [result.kind for result in descendants] == ["normal", "compensation", "compensation"]
        assert descendants[1].cause is not None and descendants[1].cause.kind == "operation"
        operation_events = [event for event in ledger.events if isinstance(event, OperationEventSnapshot)]
        assert [event.status for event in operation_events] == ["reverting", "external_succeeded", "reverted"]


async def test_fresh_compensation_is_rejected_after_outer_handler_staged_work() -> None:
    subject, _ = panel()
    calls: list[str] = []

    async def compensate(key: str) -> None:
        calls.append(key)

    with transaction() as tx:
        subject.history.record(tx, "page", compensate=CompensationSpec(compensate, lambda commit: "page"))
        subject.page = 4

    with pytest.raises(RuntimeError, match="staged changes"), transaction():
        subject.open = True
        await subject.history.undo()

    assert calls == []
    assert subject.history.entries[0].state is HistoryEntryState.READY
    assert subject.history.can_undo

    result = await subject.history.undo()

    assert result.applied
    assert calls == ["page"]


async def test_compensation_cancellation_is_retained_and_propagated() -> None:
    subject, _ = panel()
    started = anyio.Event()

    async def compensate(key: str) -> None:
        started.set()
        await anyio.sleep_forever()

    with transaction() as tx:
        subject.history.record(tx, "page", compensate=CompensationSpec(compensate, lambda commit: "cancel"))
        subject.page = 4

    async def run() -> None:
        await subject.history.undo()

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(run)
        await started.wait()
        tasks.cancel_scope.cancel()

    reversal = subject.history.entries[0].reversal
    assert isinstance(reversal, CompensatedReversal)
    execution = reversal.execution
    assert execution is not None and execution.status is CompensationStatus.CANCELLED
    assert subject.page == 4


async def test_compensation_retry_policy_stops_new_external_attempts() -> None:
    subject, _ = panel()
    calls = 0

    async def compensate(key: str) -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("unavailable")

    with transaction() as tx:
        subject.history.record(
            tx,
            "page",
            compensate=CompensationSpec(
                compensate,
                lambda commit: "bounded",
                CompensationRetryPolicy(max_attempts=1),
            ),
        )
        subject.page = 4

    assert (await subject.history.undo()).status is HistoryResultStatus.FAILED
    assert (await subject.history.undo()).status is HistoryResultStatus.FAILED
    assert calls == 1


async def test_compensation_record_round_trips_and_recovers_after_restart() -> None:
    outbox = MemoryCompensationOutbox()
    root = uuid.uuid7()
    context = OperationContext(uuid.uuid7(), None, root, "delete channel")
    original = uuid.uuid7()
    intent = CompensationIntent(context, original, "undo:channel", datetime.now(UTC))
    first = await outbox.claim(intent, CompensationRetryPolicy(max_attempts=3))
    assert first.dispatch and first.attempts == 1
    await outbox.update(intent, CompensationStatus.FAILED)
    codec = CompensationRecordCodec()

    encoded = codec.encode(outbox.records[0])
    payload = json.loads(encoded)
    assert payload["schema"] == 1
    assert payload["root_action_id"] == str(root)
    assert payload["original_action_id"] == str(original)
    malformed = payload | {"attempts": True}
    with pytest.raises(ValueError, match="corrupt schema"):
        codec.decode(json.dumps(malformed).encode())
    restored = MemoryCompensationOutbox(records=(codec.decode(encoded),))
    retry_context = OperationContext(uuid.uuid7(), context.causal_ref(), root, context.name)
    retry_intent = CompensationIntent(retry_context, original, intent.idempotency_key, datetime.now(UTC))
    retry = await restored.claim(retry_intent, CompensationRetryPolicy(max_attempts=3))

    assert retry.dispatch and retry.attempts == 2
    await restored.update(retry_intent, CompensationStatus.EXTERNAL_SUCCEEDED)
    after_success = await restored.claim(retry_intent, CompensationRetryPolicy(max_attempts=3))
    assert not after_success.dispatch


async def test_reference_compensation_outbox_retention_is_bounded() -> None:
    outbox = MemoryCompensationOutbox(limit=2)
    for index in range(3):
        context = OperationContext(uuid.uuid7(), None, None, f"attempt {index}")
        intent = CompensationIntent(context, uuid.uuid7(), f"undo:{index}", datetime.now(UTC))
        await outbox.claim(intent, CompensationRetryPolicy())

    assert [record.intent.idempotency_key for record in outbox.records] == ["undo:1", "undo:2"]
    assert outbox.dropped_records == 0, "an unsettled record carries no answer to lose"


async def test_reference_compensation_outbox_reports_a_forgotten_settled_answer() -> None:
    """Evicting a successful record permits another dispatch, so settled-record loss must be counted."""
    outbox = MemoryCompensationOutbox(limit=2)

    def intent_for(index: int) -> CompensationIntent:
        context = OperationContext(uuid.uuid7(), None, None, f"attempt {index}")
        return CompensationIntent(context, uuid.uuid7(), f"undo:{index}", datetime.now(UTC))

    settled = intent_for(0)
    await outbox.claim(settled, CompensationRetryPolicy())
    await outbox.update(settled, CompensationStatus.EXTERNAL_SUCCEEDED)
    assert not (await outbox.claim(settled, CompensationRetryPolicy())).dispatch

    for index in (1, 2):
        await outbox.claim(intent_for(index), CompensationRetryPolicy())

    assert outbox.dropped_records == 1
    assert (await outbox.claim(settled, CompensationRetryPolicy())).dispatch


def test_memory_outbox_persists_first_intent_at_the_commit_point() -> None:
    outbox = MemoryCompensationOutbox()
    root = uuid.uuid7()
    context = OperationContext(uuid.uuid7(), None, root, "delete channel")
    intent = CompensationIntent(context, uuid.uuid7(), "undo:channel", datetime.now(UTC))
    visible_at_commit: list[tuple] = []

    with transaction() as tx:
        joined = enlist(outbox, lambda: outbox.participant(intent))
        assert joined is not None
        tx.after_commit(lambda commit: visible_at_commit.append(outbox.records))

    assert visible_at_commit[0][0].intent == intent
    assert visible_at_commit[0][0].attempts == 0


def test_compensation_codec_rejects_unknown_corrupt_and_oversized_records() -> None:
    codec = CompensationRecordCodec()

    with pytest.raises(ValueError, match="unsupported"):
        codec.decode(b'{"schema":2}')
    with pytest.raises(ValueError, match="corrupt"):
        codec.decode(b"not-json")
    with pytest.raises(ValueError, match="maximum encoded size"):
        codec.decode(b" " * 65_537)


async def test_outbox_claim_failure_is_a_truthful_compensation_failure() -> None:
    class BrokenOutbox:
        async def claim(self, intent, retry):
            raise RuntimeError("outbox unavailable")

        async def update(self, intent, status, error=None) -> None:
            pass

    subject, _ = panel()

    async def compensate(key: str) -> None:
        raise AssertionError("claim failed, so external work must not start")

    stack = History(compensation_outbox=BrokenOutbox())
    with transaction() as tx:
        stack.record(tx, "page", compensate=CompensationSpec(compensate, lambda commit: "outbox"))
        subject.page = 4

    result = await stack.undo()

    assert result.status is HistoryResultStatus.FAILED
    assert result.entry is not None
    reversal = result.entry.reversal
    assert isinstance(reversal, CompensatedReversal)
    assert reversal.execution is not None
    assert reversal.execution.status is CompensationStatus.FAILED
    assert isinstance(result.error, RuntimeError)


async def test_outbox_failure_after_external_success_needs_reconciliation_before_local_inverse() -> None:
    class BrokenUpdateOutbox:
        async def claim(self, intent, retry):
            return CompensationClaim(dispatch=True, attempts=1, status=CompensationStatus.REVERTING)

        async def update(self, intent, status, error=None) -> None:
            raise RuntimeError("cannot persist external success")

    subject, _ = panel()
    calls: list[str] = []

    async def compensate(key: str) -> None:
        calls.append(key)

    stack = History(compensation_outbox=BrokenUpdateOutbox())
    with transaction() as tx:
        stack.record(tx, "page", compensate=CompensationSpec(compensate, lambda commit: "outbox"))
        subject.page = 4

    result = await stack.undo()
    repeated = await stack.undo()

    assert result.status is HistoryResultStatus.NEEDS_RECONCILIATION
    assert repeated is result
    assert subject.page == 4
    assert calls == ["outbox"]


def test_readonly_action_cannot_record_history() -> None:
    subject, _ = panel()
    with readonly_transaction() as tx, pytest.raises(ReactiveWriteError, match="nothing to record"):
        subject.history.record(tx, "read")
    assert not subject.history.entries


async def test_saved_operation_redoes_actual_inverse_without_restoring_ui_state() -> None:
    values = [2]

    class Operation:
        def __init__(self, target: int) -> None:
            self.target = target

        async def reverse(self) -> Operation:
            previous = values[0]
            values[0] = self.target
            return Operation(previous)

    subject, _ = panel()
    with transaction() as tx:
        subject.page = 3
        subject.history.record_operation(tx, "Save", Operation(1))
    assert (await subject.history.undo()).applied
    assert values == [1]
    assert subject.page == 3
    assert (await subject.history.redo()).applied
    assert values == [2]
    assert (await subject.history.undo()).applied
    assert values == [1]


async def test_uncertain_saved_operation_is_not_retried() -> None:
    calls = []

    class Operation:
        async def reverse(self) -> Operation:
            calls.append("committed")
            raise RuntimeError("connection lost after commit")

    stack = History()
    with transaction() as tx:
        stack.record_operation(tx, "Save", Operation())
    result = await stack.undo()
    assert result.status is HistoryResultStatus.NEEDS_RECONCILIATION
    assert await stack.undo() is result
    assert calls == ["committed"]


async def test_committed_receipt_survives_ui_rollback_and_duplicate_delivery() -> None:
    class Operation:
        async def reverse(self) -> Operation:
            return self

    stack = History()
    operation_id = uuid.uuid4()
    operation = Operation()
    with pytest.raises(ValueError, match="render failed"), transaction():
        stack.accept_committed("Saved", operation, operation_id=operation_id)
        raise ValueError("render failed")
    entry = stack.entries[0]
    assert stack.accept_committed("Saved", operation, operation_id=operation_id) is entry
    assert (await stack.undo()).applied
    assert stack.accept_committed("Saved", operation, operation_id=operation_id) is entry
    assert not stack.entries
    assert stack.redoable == (entry,)


async def test_external_receipt_retention_and_target_invalidation() -> None:
    class Lease:
        def __init__(self) -> None:
            self.releases = 0

        def release(self) -> None:
            self.releases += 1

    class Operation:
        def __init__(self) -> None:
            self.lease = Lease()

        def retain(self) -> Lease:
            return self.lease

        async def reverse(self) -> Operation:
            return self

    stack = History(limit=2)
    operations = [Operation() for _ in range(4)]
    for index, operation in enumerate(operations[:3]):
        stack.accept_committed(str(index), operation, operation_id=uuid.uuid4(), targets=frozenset({str(index)}))
    assert [operation.lease.releases for operation in operations] == [1, 0, 0, 0]
    assert (await stack.undo()).applied
    stack.discard_targets(frozenset({"1"}))
    assert [operation.lease.releases for operation in operations] == [1, 1, 0, 0]
    assert len(stack.redoable) == 1
    stack.accept_committed("New branch", operations[3], operation_id=uuid.uuid4())
    assert operations[2].lease.releases == 1
    stack.clear()
    assert [operation.lease.releases for operation in operations] == [1, 1, 1, 1]
