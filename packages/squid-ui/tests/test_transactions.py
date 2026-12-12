"""Transaction staging, rollback, write restrictions, participant ordering, and commit hooks."""

import asyncio
from dataclasses import dataclass
from typing import Any, override

import pytest

from squid_reactivity import ReactiveWriteError, export_state, restore_state, transaction
from squid_reactivity.transactions import (
    TransactionCommit,
    UndeclaredStateError,
    enlist,
    readonly_transaction,
)
from squid_ui import Component, computed, state
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.runtime import ComponentRuntime


class Uncopyable:
    """Represent an opaque collaborator that fails if transactional state tries to deep-copy it."""

    def __deepcopy__(self, memo: dict[int, object]) -> Uncopyable:
        message = "a reference-copied field was deep-copied"
        raise AssertionError(message)


class Panel(Component[DiscordTarget]):
    declared: int = state(0, persist=True)
    service: Uncopyable = state(opaque=True)
    handles: list[Uncopyable] = state(opaque=True)

    def __init__(self, service: Uncopyable) -> None:
        self.service = service
        self.handles = [service]
        self.undeclared = "before"

    @override
    def render(self):
        return Text(str(self.declared))


def attached[ComponentT: Component[Any, Any]](component: ComponentT) -> ComponentT:
    """Attach a runtime so tests can observe invalidation and mounted component behavior."""
    ComponentRuntime(component)
    return component


class TestUndeclaredWrites:
    def test_a_writable_action_rejects_them_too(self):
        panel = attached(Panel(Uncopyable()))
        with pytest.raises(UndeclaredStateError, match=r"Panel\.undeclared"), transaction():
            panel.undeclared = "after"


class TestOpaqueState:
    def test_it_cannot_be_persisted(self):
        with pytest.raises(TypeError, match="not serializable"):
            state(opaque=True, persist=True)


class TestStaging:
    """Writes are held in the transaction's overlay until it commits."""

    def test_an_action_reads_its_own_writes(self):
        panel = attached(Panel(Uncopyable()))
        with transaction():
            panel.declared = 7
            assert panel.declared == 7
        assert panel.declared == 7

    def test_another_task_does_not(self):
        """Coordinate the reader between staging and commit to check that uncommitted state stays private."""
        panel = attached(Panel(Uncopyable()))
        seen: dict[str, int] = {}

        async def both() -> None:
            staged, observed = asyncio.Event(), asyncio.Event()

            async def action() -> None:
                with transaction():
                    panel.declared = 7
                    staged.set()
                    await observed.wait()
                    seen["action"] = panel.declared

            async def bystander() -> None:
                await staged.wait()
                seen["bystander"] = panel.declared
                observed.set()

            async with asyncio.TaskGroup() as group:
                group.create_task(action())
                group.create_task(bystander())

        asyncio.run(both())
        assert seen == {"bystander": 0, "action": 7}
        assert panel.declared == 7

    def test_rolling_back_is_dropping_the_overlay(self):
        panel = attached(Panel(Uncopyable()))
        with pytest.raises(RuntimeError, match="abort"), transaction():
            panel.declared = 7
            panel.declared = 9
            message = "abort"
            raise RuntimeError(message)
        assert panel.declared == 0

    def test_a_rolled_back_computed_goes_back_with_its_source(self):
        class Derived(Component[DiscordTarget]):
            count: int = state(0)

            @computed
            def doubled(self) -> int:
                return self.count * 2

            @override
            def render(self):
                return Text(str(self.doubled))

        component = attached(Derived())
        assert component.doubled == 0
        with pytest.raises(RuntimeError, match="abort"), transaction():
            component.count = 4
            assert component.doubled == 8
            message = "abort"
            raise RuntimeError(message)
        assert component.doubled == 0


class TestStateWithoutAnInitialValue:
    def test_it_round_trips_through_a_snapshot(self):
        class Late(Component[DiscordTarget]):
            value: int = state(persist=True)

            def __init__(self, value: int) -> None:
                self.value = value

            @override
            def render(self):
                return Text("")

        assert export_state(Late(3)) == {"value": 3}
        restored = Late(0)
        restore_state(restored, {"value": 3})
        assert restored.value == 3


class TestMutatedInPlace:
    def test_it_announces_a_committed_signal_once(self):
        class Reader(Panel):
            @override
            def render(self):
                return Text(str(self.service))

        panel = Reader(Uncopyable())
        runtime = ComponentRuntime(panel)
        runtime.commit(runtime.prepare())

        revision = runtime.revision
        with transaction():
            panel.mutated(panel.service)
            panel.mutated(panel.service)

        assert runtime.dirty is True
        assert runtime.revision == revision + 1


class TestTransactionCommitHooks:
    """Committed patches provide the before/after state used by runtime.History."""

    def test_a_rollback_runs_no_hooks(self):
        panel = attached(Panel(Uncopyable()))
        seen: list[TransactionCommit] = []
        with pytest.raises(RuntimeError), transaction() as tx:
            tx.after_commit(lambda commit: seen.append(commit))
            panel.declared = 7
            message = "the action failed"
            raise RuntimeError(message)
        assert seen == []


class Watched(Panel):
    """A panel that records the notifications a commit sends it."""

    def __init__(self, service: Uncopyable) -> None:
        # Before the base constructor: assigning declared state notifies straight away.
        self.notified: list[frozenset[str]] = []
        super().__init__(service)

    @override
    def on_state_commit(self, names: frozenset[str]) -> None:
        self.notified.append(names)
        super().on_state_commit(names)


def watched() -> Watched:
    """An attached panel whose notification log starts after construction."""
    panel = attached(Watched(Uncopyable()))
    panel.notified.clear()
    return panel


@dataclass
class Recorder:
    """A participant that logs the protocol calls it receives."""

    log: list[str]
    name: str
    fail: str = ""
    """Which call raises, if any."""
    applied: str = ""
    """What `apply` was handed, if it ran."""

    def _step(self, step: str) -> None:
        self.log.append(f"{self.name}.{step}")
        if self.fail == step:
            message = f"{self.name} rejected the action"
            raise RuntimeError(message)

    def prepare(self, view) -> str:
        self._step("prepare")
        return f"{self.name}.prepared"

    def describe_change(self, prepared: str) -> None:
        return None

    def apply(self, prepared: str) -> None:
        # Recorded, so the ordering tests also prove each participant is handed back its
        # own prepared value rather than another's.
        self.applied = prepared
        self._step("apply")

    def abort(self, prepared: str | None, cause: BaseException) -> None:
        self._step("abort")

    def finalize(self, prepared: str) -> None:
        self._step("finalize")


class TestActionParticipants:
    """Participants join their own staged work to the reactive transaction protocol."""

    def test_every_participant_prepares_before_any_applies(self):
        log: list[str] = []
        with transaction():
            first = enlist(object(), lambda: Recorder(log, "a"))
            second = enlist(object(), lambda: Recorder(log, "b"))
        assert log == [
            "a.prepare",
            "b.prepare",
            "a.apply",
            "b.apply",
            "a.finalize",
            "b.finalize",
        ]
        assert first is not None and second is not None
        assert (first.applied, second.applied) == ("a.prepared", "b.prepared")

    def test_a_rejected_prepare_applies_nothing_and_rolls_state_back(self):
        log: list[str] = []
        panel = watched()
        with pytest.raises(RuntimeError, match="a rejected the action"), transaction():
            panel.declared = 7
            enlist(object(), lambda: Recorder(log, "a", fail="prepare"))
            enlist(object(), lambda: Recorder(log, "b"))
        assert "a.apply" not in log and "b.apply" not in log
        assert log.count("a.abort") == 1 and log.count("b.abort") == 1
        assert panel.declared == 0
        assert panel.notified == []

    def test_parallel_read_actions_cannot_stage_writes(self):
        with pytest.raises(ReactiveWriteError, match="read-only"), readonly_transaction():
            enlist(object(), lambda: Recorder([], "a"))


class TestCommitFailures:
    """Commit hooks run after publication; their failures cannot undo published state."""

    def test_a_raising_hook_leaves_the_action_committed_and_reported(self):
        """A failed commit observer must not roll back state or suppress invalidation."""
        panel = watched()

        def explode(commit: TransactionCommit) -> None:
            message = "the recorder failed"
            raise RuntimeError(message)

        with transaction() as tx:
            tx.after_commit(explode)
            panel.declared = 7
        assert panel.declared == 7
        assert panel.notified == [frozenset({"declared"})]


class TestPrePublicationRollback:
    """What a failed action puts back, and what it must leave alone."""

    def test_a_failed_action_does_not_clobber_a_write_it_never_saw(self):
        """Bypass the overlay to simulate another writer publishing while this action is staged.

        Rollback must discard this action's overlay without restoring its stale before-value
        over the independent write.
        """
        component = attached(Panel(Uncopyable()))
        with pytest.raises(RuntimeError, match="abort"), transaction():
            component.declared = 1
            component.__dict__["__state_declared"].write(99)
            message = "abort"
            raise RuntimeError(message)
        assert component.declared == 99
