"""Commit-ledger history and version-conditional undo/redo."""

import uuid
from typing import override

import pytest

from squid_reactivity import transaction
from squid_reactivity.transactions import ReversalPlan, TransactionContribution, enlist
from squid_ui import Component, Reactive, state
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.runtime import (
    ComponentRuntime,
    History,
    HistoryEntryState,
    HistoryResultStatus,
    history,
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


def panel() -> tuple[Panel, Workspace]:
    workspace = Workspace()
    subject = Panel(workspace)
    ComponentRuntime(subject)
    return subject, workspace


def test_one_entry_captures_the_whole_committed_action() -> None:
    subject, workspace = panel()
    with transaction() as tx:
        subject.history.record(tx, "select")
        subject.open = True
        workspace.selected = 7

    entry = subject.history.entries[0]
    assert isinstance(entry.reversal, ReversalPlan)
    assert len(entry.reversal.cells) == 2
    assert entry.state is HistoryEntryState.READY


async def test_undo_preserves_unrelated_later_work() -> None:
    subject, workspace = panel()
    initial_selection = workspace.selected

    def restore(selection: int | None) -> None:
        workspace.selected = selection

    edits = subject.history.project(read=lambda: workspace.selected, restore=restore)
    with transaction() as tx:
        edits.record(tx, "select")
        workspace.selected = 7
        subject.page = 4

    result = await subject.history.undo()

    assert result.status is HistoryResultStatus.APPLIED
    assert workspace.selected == initial_selection
    assert subject.page == 4
    with transaction() as tx:
        edits.record(tx, "navigate")
        subject.page = 5
    assert (await subject.history.redo()).applied
    assert workspace.selected == 7
    assert subject.page == 5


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


async def test_settlement_uses_the_confirmed_inverse_and_never_repeats_a_write() -> None:
    stack = History()
    calls = []

    class Inverse:
        async def reverse(self) -> Inverse:
            calls.append("redo")
            return self

    class Operation:
        async def reverse(self) -> Inverse:
            calls.append("undo")
            raise ConnectionError

    key = uuid.uuid4()
    stack.accept_committed("Saved", Operation(), operation_id=key)
    await stack.undo()
    stack.settle_reversal(key, inverse=None)
    await stack.undo()
    stack.settle_reversal(key, inverse=Inverse())
    assert (await stack.redo()).applied
    assert calls == ["undo", "undo", "redo"]
