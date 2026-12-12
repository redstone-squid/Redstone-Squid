"""Durable UI sessions checkpoint their message-root trees and recover them in a later runtime.

Tests share an in-memory store across runtime instances to exercise claims, replacement,
membership, and recovery. FakeFrontend supplies message harnesses instead of Discord network I/O.
"""

import asyncio
import gc
import json
import time
import weakref
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import override

import anyio
import pytest

import squid_ui as sl
import squid_ui.ext.discord
from squid_storage import ClaimToken, SessionRecord
from squid_ui.ext.discord import Everyone, SessionKey, SessionManager
from squid_ui.ext.discord.delivery import DeliveryResult, MessageDestination
from squid_ui.ext.discord.durability import (
    ComponentRegistry,
    DurabilityHealth,
    DurableAddress,
    DurableSession,
    DurableSessionCodec,
    DurableSessionRuntime,
    MemorySessionStore,
    MessageRootStateError,
    Missing,
    NotDurable,
    Promoted,
    Reconnected,
    RecoveredBinding,
    Unreachable,
)
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.sessions import (
    AdmissionSpec,
    MembershipStatus,
    Opened,
    OpenResult,
    Rejected,
    RejectionReason,
    Session,
    Unprotected,
)
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import delivered_to, message_harness
from squid_ui.profiling import PresentationStatus


class Counter(sl.Component[ComponentsV2Target]):
    count: int = sl.state(0, persist=True)

    @override
    def render(self):
        return Text(f"count {self.count}")


class HiddenDraft(sl.Component[ComponentsV2Target]):
    advanced: bool = sl.state(False, persist=True)

    @override
    def render(self):
        return Text("Draft")


@dataclass(slots=True)
class FakeFrontend:
    """Simulate promotion and reconnection using message harnesses.

    Reconnection sends a fresh presentation to a harness with the recorded ID; it does not
    exercise Discord message lookup or native persistent-view registration.
    """

    reject_next: bool = False
    missing_ids: frozenset[str] = frozenset()
    unreachable_ids: frozenset[str] = frozenset()

    async def promote(self, message_root: squid_ui.ext.discord.MessageRoot, result: DeliveryResult):
        if self.reject_next:
            self.reject_next = False
            return NotDurable("test destination is temporary")
        if result.message is None or result.handle is None or result.ephemeral:
            return NotDurable("message has no durable binding")
        await message_root.adopt_handle(result.handle)
        return Promoted(
            DurableAddress(result.message.channel.id, result.message.id),
            result.handle,
        )

    async def reconnect(self, bindings: Sequence[RecoveredBinding]):
        missing = tuple(
            binding.record_message_root_id for binding in bindings if binding.record_message_root_id in self.missing_ids
        )
        if missing:
            return Missing(missing, tuple("test message is gone" for _ in missing))
        unreachable = tuple(
            binding.record_message_root_id
            for binding in bindings
            if binding.record_message_root_id in self.unreachable_ids
        )
        if unreachable:
            return Unreachable(unreachable, tuple("test frontend is unavailable" for _ in unreachable))
        for binding in bindings:
            await binding.message_root.send(delivered_to(message_harness(message_id=binding.address.message_id)))
        return Reconnected(tuple(binding.record_message_root_id for binding in bindings))


def components() -> ComponentRegistry:
    registry = ComponentRegistry()
    registry.register_root(
        "counter",
        version=1,
        restore=lambda context: squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None),
    )
    registry.register_root(
        "hidden-draft",
        version=1,
        restore=lambda context: squid_ui.ext.discord.MessageRoot(HiddenDraft(), access=Everyone(), timeout=None),
    )
    return registry


def runtime(
    store: MemorySessionStore,
    frontend: FakeFrontend,
    *,
    sessions: SessionManager | None = None,
    clock: Callable[[], float] = time.time,
) -> DurableSessionRuntime:
    return DurableSessionRuntime(
        sessions=SessionManager() if sessions is None else sessions,
        components=components(),
        store=store,
        frontend=frontend,
        lease_seconds=1.0,
        maintenance_interval=0.01,
        clock=clock,
    )


async def open_counter(
    runtime: DurableSessionRuntime,
    *,
    message_id: int = 99,
    key: SessionKey | None = None,
    expires_at: float | None = None,
):
    message_root = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)
    result = await runtime.open(
        message_root,
        delivered_to(message_harness(message_id=message_id)),
        recipe="counter",
        key=SessionKey.user("counter", 7) if key is None else key,
        actor_id=7,
        expires_at=expires_at,
    )
    return message_root, result


@dataclass
class Pause:
    """Hold an operation at a known await until the test releases it."""

    entered: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)

    async def __call__(self) -> None:
        self.entered.set()
        await self.release.wait()


async def attach_counter(
    session: Session,
    child: squid_ui.ext.discord.MessageRoot,
    destination: MessageDestination,
    *,
    parent: squid_ui.ext.discord.MessageRoot | None = None,
) -> OpenResult:
    if isinstance(session, DurableSession):
        return await session.attach(child, destination, recipe="counter", parent=parent)
    return await session.attach(child, destination, parent=parent)


@asynccontextmanager
async def lifecycle_session(mode: str, frontend: FakeFrontend) -> AsyncGenerator[tuple[Session, MemorySessionStore]]:
    """Yield a local, newly durable, or recovered session for the same attachment-lifetime tests."""
    store = MemorySessionStore()
    if mode == "ordinary":
        opened = await SessionManager().open(
            squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None),
            delivered_to(message_harness()),
        )
        assert isinstance(opened, Opened)
        try:
            yield opened.session, store
        finally:
            await opened.session.finish()
        return

    if mode == "recovered":
        first = runtime(store, frontend)
        async with anyio.create_task_group() as tasks:
            await tasks.start(first.run)
            _, opened = await open_counter(first)
            assert isinstance(opened, Opened)
            child = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)
            await attach_counter(opened.session, child, delivered_to(message_harness(message_id=100)))
            tasks.cancel_scope.cancel()

    durable = runtime(store, frontend)
    async with anyio.create_task_group() as tasks:
        await tasks.start(durable.run)
        if mode == "recovered":
            session = next(durable.sessions.active())
        else:
            _, opened = await open_counter(durable)
            assert isinstance(opened, Opened)
            session = opened.session
        try:
            yield session, store
        finally:
            await session.finish()
            tasks.cancel_scope.cancel()


@pytest.mark.parametrize(
    ("mode", "stage"),
    [
        ("ordinary", "delivery"),
        ("durable", "delivery"),
        ("durable", "promotion"),
        ("recovered", "delivery"),
        ("recovered", "promotion"),
    ],
)
@pytest.mark.parametrize("close_parent_only", [False, True])
async def test_closure_during_attachment_leaves_no_orphan(
    mode: str, stage: str, close_parent_only: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    frontend = FakeFrontend()
    with anyio.fail_after(3):
        async with lifecycle_session(mode, frontend) as (session, store):
            parent = session.root
            if close_parent_only:
                parent = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)
                await attach_counter(session, parent, delivered_to(message_harness(message_id=101)))
            child = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)
            pause = Pause()
            promote = FakeFrontend.promote

            async def paused_promote(
                self: FakeFrontend, root: squid_ui.ext.discord.MessageRoot, result: DeliveryResult
            ) -> Promoted | NotDurable:
                if stage == "promotion":
                    await pause()
                return await promote(self, root, result)

            monkeypatch.setattr(FakeFrontend, "promote", paused_promote)
            destination = delivered_to(message_harness(message_id=102))

            async def deliver(payload: MessagePayload) -> DeliveryResult:
                if stage == "delivery":
                    await pause()
                return await destination(payload)

            results: list[OpenResult] = []

            async def attach() -> None:
                results.append(await attach_counter(session, child, deliver, parent=parent))

            async with anyio.create_task_group() as tasks:
                tasks.start_soon(attach)
                await pause.entered.wait()
                await parent.finish()
                pause.release.set()

            assert len(results) == 1 and isinstance(results[0], Rejected)
            assert results[0].reason is RejectionReason.SESSION_FINISHED
            assert child.finished
            await child.wait()
            assert child not in session.message_roots
            assert session._manager.session_for(child) is None
            if not close_parent_only:
                assert await store.list() == ()


@pytest.mark.parametrize("mode", ["ordinary", "durable", "recovered"])
async def test_completed_children_are_collectible_while_session_stays_open(mode: str) -> None:
    async with lifecycle_session(mode, FakeFrontend()) as (session, _store):
        references: list[weakref.ReferenceType[squid_ui.ext.discord.MessageRoot]] = []
        child = None
        for child in session.message_roots[1:]:
            references.append(weakref.ref(child))
            await child.finish()
        for _ in range(3):
            child = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)
            references.append(weakref.ref(child))
            await attach_counter(session, child, delivered_to(message_harness(message_id=100)))
            await child.finish()
        del child
        await anyio.sleep(0)
        gc.collect()

        assert session.message_roots == (session.root,)
        assert not session.root.finished
        assert all(reference() is None for reference in references)


@pytest.mark.parametrize("interrupt", ["cancel", "error", "refuse"])
async def test_interrupted_promotion_transfers_delivered_child_to_cleanup(
    interrupt: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    frontend = FakeFrontend()
    with anyio.fail_after(3):
        async with lifecycle_session("durable", frontend) as (session, _store):
            child = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)
            pause = Pause()
            scope = anyio.CancelScope()

            async def promote(
                self: FakeFrontend, root: squid_ui.ext.discord.MessageRoot, result: DeliveryResult
            ) -> NotDurable:
                await pause()
                if interrupt == "error":
                    raise ValueError("promotion failed")
                return NotDurable("temporary delivery")

            monkeypatch.setattr(FakeFrontend, "promote", promote)

            async def attach() -> None:
                with scope:
                    if interrupt == "error":
                        with pytest.raises(ValueError, match="promotion failed"):
                            await attach_counter(session, child, delivered_to(message_harness(message_id=100)))
                    else:
                        result = await attach_counter(session, child, delivered_to(message_harness(message_id=100)))
                        assert isinstance(result, Rejected)

            async with anyio.create_task_group() as tasks:
                tasks.start_soon(attach)
                await pause.entered.wait()
                if interrupt == "cancel":
                    scope.cancel()
                else:
                    pause.release.set()

            assert child.finished
            await child.wait()
            assert session.message_roots == (session.root,)
            assert session._manager.session_for(child) is None


async def test_open_publishes_one_whole_session_and_finish_deletes_it() -> None:
    store = MemorySessionStore()
    durable = runtime(store, FakeFrontend())

    async with anyio.create_task_group() as tasks:
        report = await tasks.start(durable.run)
        message_root, result = await open_counter(durable)

        assert report.restored == ()
        assert isinstance(result, Opened)
        assert isinstance(result.session, DurableSession)
        records = await store.list()
        assert len(records) == 1
        record = DurableSessionCodec.loads(records[0].record_payload)
        assert record.key == SessionKey.user("counter", 7)
        assert tuple(state.id for state in record.message_roots) == ("root",)

        await result.session.finish()
        assert await store.list() == ()
        assert message_root.finished
        tasks.cancel_scope.cancel()


async def test_initial_summary_records_the_opener_as_a_participant() -> None:
    store = MemorySessionStore()
    durable = runtime(store, FakeFrontend())

    async with anyio.create_task_group() as tasks:
        await tasks.start(durable.run)
        _, result = await open_counter(durable)

        assert isinstance(result, Opened)
        records = await store.list()
        assert json.loads(records[0].snapshot_payload)["members"] == [7]
        tasks.cancel_scope.cancel()


async def test_a_remote_summary_protects_another_user_from_replacement() -> None:
    """A second live process protects an incumbent from the summary alone."""
    store = MemorySessionStore()
    key = SessionKey.guild("counter", 5)
    first = runtime(store, FakeFrontend())

    async with anyio.create_task_group() as tasks:
        await tasks.start(first.run)
        _, opened = await open_counter(first, key=key)
        assert isinstance(opened, Opened)

        # The first process keeps its claim, so the second cannot recover the record and
        # holds no live session for the key: the stored summary is its only evidence.
        second = runtime(store, FakeFrontend())
        async with anyio.create_task_group() as inner:
            report = await inner.start(second.run)
            assert len(report.claimed_elsewhere) == 1

            message_root = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)
            result = await second.open(
                message_root,
                delivered_to(message_harness(message_id=100)),
                recipe="counter",
                key=key,
                actor_id=9,
            )

            assert isinstance(result, Rejected)
            assert result.reason is RejectionReason.PROTECTED
            assert result.occupants[0].participants == frozenset({7})
            assert not result.occupants[0].is_local
            assert message_root.handle is None
            inner.cancel_scope.cancel()
        tasks.cancel_scope.cancel()


async def test_purge_reports_missing_records_while_runtime_is_supervised() -> None:
    durable = runtime(MemorySessionStore(), FakeFrontend())

    async with anyio.create_task_group() as tasks:
        await tasks.start(durable.run)

        result = await durable.purge(("missing",))

        assert result[0].record_key == "missing"
        assert not result[0].deleted
        assert result[0].reason == "missing or claimed elsewhere"
        tasks.cancel_scope.cancel()


async def test_suppressed_runtime_commit_checkpoints_hidden_component_state() -> None:
    store = MemorySessionStore()
    durable = runtime(store, FakeFrontend())
    component = HiddenDraft()
    message_root = squid_ui.ext.discord.MessageRoot(component, access=Everyone(), timeout=None)

    async with anyio.create_task_group() as tasks:
        await tasks.start(durable.run)
        opened = await durable.open(
            message_root,
            delivered_to(message_harness(message_id=7)),
            recipe="hidden-draft",
            key=SessionKey.user("hidden-draft", 7),
            actor_id=7,
        )
        assert isinstance(opened, Opened)
        component.advanced = True
        message_root.invalidate()

        assert await message_root.refresh() is PresentationStatus.UNCHANGED

        with anyio.fail_after(1):
            while True:
                stored = await store.load(opened.session.id)
                assert stored is not None
                snapshot = DurableSessionCodec.loads(stored.record_payload).message_roots[0].state
                if snapshot.components[0].state.get("advanced") is True:
                    break
                await anyio.sleep(0)
        tasks.cancel_scope.cancel()


async def test_failed_promotion_keeps_the_durable_incumbent() -> None:
    store = MemorySessionStore()
    frontend = FakeFrontend()
    sessions = SessionManager()
    durable = runtime(store, frontend, sessions=sessions)

    async with anyio.create_task_group() as tasks:
        await tasks.start(durable.run)
        _, first = await open_counter(durable, message_id=1)
        assert isinstance(first, Opened)
        first_record = (await store.list())[0]
        frontend.reject_next = True

        _, replacement = await open_counter(durable, message_id=2)

        assert isinstance(replacement, NotDurable)
        assert await store.load(first_record.key) == first_record
        assert sessions.get(SessionKey.user("counter", 7)) == (first.session,)
        tasks.cancel_scope.cancel()


async def test_attached_message_root_is_checkpointed_in_the_same_record() -> None:
    store = MemorySessionStore()
    durable = runtime(store, FakeFrontend())

    async with anyio.create_task_group() as tasks:
        await tasks.start(durable.run)
        _, opened = await open_counter(durable, message_id=1)
        assert isinstance(opened, Opened)
        child = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)

        attached = await opened.session.attach(
            child,
            delivered_to(message_harness(message_id=2)),
            recipe="counter",
            actor_id=8,
        )

        assert isinstance(attached, Opened)
        record = DurableSessionCodec.loads((await store.list())[0].record_payload)
        assert len(record.message_roots) == 2
        assert record.message_roots[1].parent_id == "root"
        assert record.message_roots[1].actor_id == 8

        raw = json.loads(DurableSessionCodec.dumps(record))
        grandchild = dict(raw["message_roots"][1])
        grandchild["id"] = "grandchild"
        grandchild["parent_id"] = raw["message_roots"][1]["id"]
        raw["message_roots"].insert(1, grandchild)
        with pytest.raises(MessageRootStateError, match="parents must precede"):
            DurableSessionCodec.loads(json.dumps(raw))

        raw["message_roots"].pop(1)
        raw["opened_at"] = float("nan")
        with pytest.raises(MessageRootStateError, match="finite number"):
            DurableSessionCodec.loads(json.dumps(raw))
        tasks.cancel_scope.cancel()


async def test_task_start_handshake_recovers_after_the_previous_runtime_releases_its_claim() -> None:
    store = MemorySessionStore()
    first_runtime = runtime(store, FakeFrontend())

    async with anyio.create_task_group() as tasks:
        await tasks.start(first_runtime.run)
        _, opened = await open_counter(first_runtime, message_id=123)
        assert isinstance(opened, Opened)
        tasks.cancel_scope.cancel()

    second_sessions = SessionManager()
    second_runtime = runtime(store, FakeFrontend(), sessions=second_sessions)
    async with anyio.create_task_group() as tasks:
        report = await tasks.start(second_runtime.run)

        assert len(report.restored) == 1
        recovered = second_sessions.get(SessionKey.user("counter", 7))
        assert len(recovered) == 1
        assert isinstance(recovered[0], DurableSession)
        tasks.cancel_scope.cancel()


async def test_remote_summaries_participate_in_distributed_cardinality() -> None:
    store = MemorySessionStore()
    first_runtime = runtime(store, FakeFrontend())
    first_runtime.owner = "first"

    async with anyio.create_task_group() as tasks:
        await tasks.start(first_runtime.run)
        _, first = await open_counter(first_runtime, message_id=1)
        assert isinstance(first, Opened)

        contender = runtime(store, FakeFrontend())
        contender.owner = "second"
        async with anyio.create_task_group() as contender_tasks:
            report = await contender_tasks.start(contender.run)
            assert len(report.claimed_elsewhere) == 1
            message_root = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)
            result = await contender.open(
                message_root,
                delivered_to(message_harness(message_id=2)),
                recipe="counter",
                key=SessionKey.user("counter", 7),
                admission=AdmissionSpec(replacement=Unprotected()),
                actor_id=7,
            )
            assert isinstance(result, Opened)
            assert await store.load(first.session.id) is None
            contender_tasks.cancel_scope.cancel()
        tasks.cancel_scope.cancel()


async def test_corrupt_record_does_not_block_healthy_recovery() -> None:
    store = MemorySessionStore()
    first_runtime = runtime(store, FakeFrontend())
    broken_id: str | None = None

    async with anyio.create_task_group() as tasks:
        await tasks.start(first_runtime.run)
        _, healthy = await open_counter(first_runtime, message_id=1, key=SessionKey.user("healthy", 7))
        _, broken = await open_counter(first_runtime, message_id=2, key=SessionKey.user("broken", 7))
        assert isinstance(healthy, Opened)
        assert isinstance(broken, Opened)
        broken_id = broken.session.id
        tasks.cancel_scope.cancel()

    assert broken_id is not None, "the first runtime must have opened both sessions"

    stored = await store.load(broken_id)
    assert stored is not None
    token = await store.claim(broken_id, "corruptor", 1.0)
    assert token is not None
    assert await store.save(token, stored.snapshot_payload, "{")
    assert await store.release(token)

    second_runtime = runtime(store, FakeFrontend())
    async with anyio.create_task_group() as tasks:
        report = await tasks.start(second_runtime.run)

        assert tuple(item.session_key for item in report.restored) == (SessionKey.user("healthy", 7),)
        assert tuple(item.record_key for item in report.incompatible) == (broken_id,)
        assert await store.load(broken_id) is not None
        tasks.cancel_scope.cancel()


async def test_missing_root_is_reported_and_deleted() -> None:
    store = MemorySessionStore()
    first_runtime = runtime(store, FakeFrontend())
    record_id: str | None = None

    async with anyio.create_task_group() as tasks:
        await tasks.start(first_runtime.run)
        _, opened = await open_counter(first_runtime)
        assert isinstance(opened, Opened)
        record_id = opened.session.id
        tasks.cancel_scope.cancel()

    assert record_id is not None, "the first runtime must have opened the session"

    second_runtime = runtime(store, FakeFrontend(missing_ids=frozenset({"root"})))
    async with anyio.create_task_group() as tasks:
        report = await tasks.start(second_runtime.run)

        assert tuple(item.record_key for item in report.missing) == (record_id,)
        assert await store.load(record_id) is None
        tasks.cancel_scope.cancel()


async def test_missing_child_is_pruned_from_the_whole_session_record() -> None:
    store = MemorySessionStore()
    first_runtime = runtime(store, FakeFrontend())
    child_id: str | None = None
    record_id: str | None = None

    async with anyio.create_task_group() as tasks:
        await tasks.start(first_runtime.run)
        _, opened = await open_counter(first_runtime, message_id=1)
        assert isinstance(opened, Opened)
        child = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)
        attached = await opened.session.attach(
            child,
            delivered_to(message_harness(message_id=2)),
            recipe="counter",
            actor_id=8,
        )
        assert isinstance(attached, Opened)
        stored = await store.load(opened.session.id)
        assert stored is not None
        child_id = DurableSessionCodec.loads(stored.record_payload).message_roots[1].id
        record_id = opened.session.id
        tasks.cancel_scope.cancel()

    assert child_id is not None and record_id is not None, "the first runtime must have attached the child"

    second_runtime = runtime(store, FakeFrontend(missing_ids=frozenset({child_id})))
    async with anyio.create_task_group() as tasks:
        report = await tasks.start(second_runtime.run)

        assert tuple(item.record_key for item in report.restored) == (record_id,)
        with anyio.fail_after(1):
            while True:
                stored = await store.load(record_id)
                assert stored is not None
                if len(DurableSessionCodec.loads(stored.record_payload).message_roots) == 1:
                    break
                await anyio.sleep(0)
        tasks.cancel_scope.cancel()


async def test_expired_record_is_deleted_before_reconnection() -> None:
    store = MemorySessionStore()
    first_runtime = runtime(store, FakeFrontend(), clock=lambda: 0.0)
    record_id: str | None = None

    async with anyio.create_task_group() as tasks:
        await tasks.start(first_runtime.run)
        _, opened = await open_counter(first_runtime, expires_at=10.0)
        assert isinstance(opened, Opened)
        record_id = opened.session.id
        tasks.cancel_scope.cancel()

    assert record_id is not None, "the first runtime must have opened the session"

    second_runtime = runtime(store, FakeFrontend(), clock=lambda: 11.0)
    async with anyio.create_task_group() as tasks:
        report = await tasks.start(second_runtime.run)

        assert tuple(item.record_key for item in report.expired) == (record_id,)
        assert await store.load(record_id) is None
        tasks.cancel_scope.cancel()


async def test_unreachable_record_is_retained_and_released() -> None:
    store = MemorySessionStore()
    first_runtime = runtime(store, FakeFrontend())
    record_id: str | None = None

    async with anyio.create_task_group() as tasks:
        await tasks.start(first_runtime.run)
        _, opened = await open_counter(first_runtime)
        assert isinstance(opened, Opened)
        record_id = opened.session.id
        tasks.cancel_scope.cancel()

    assert record_id is not None, "the first runtime must have opened the session"

    second_runtime = runtime(store, FakeFrontend(unreachable_ids=frozenset({"root"})))
    async with anyio.create_task_group() as tasks:
        report = await tasks.start(second_runtime.run)

        assert tuple(item.record_key for item in report.unreachable) == (record_id,)
        assert await store.load(record_id) is not None
        probe = await store.claim(record_id, "later-runtime", 1.0)
        assert probe is not None
        assert await store.release(probe)
        tasks.cancel_scope.cancel()


async def test_a_durable_join_is_checkpointed_and_survives_recovery() -> None:
    store = MemorySessionStore()
    key = SessionKey.guild("counter", 5)

    async with anyio.create_task_group() as tasks:
        first = runtime(store, FakeFrontend())
        await tasks.start(first.run)
        message_root = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)
        opened = await first.open(
            message_root,
            delivered_to(message_harness(message_id=99)),
            recipe="counter",
            key=key,
            actor_id=7,
            capacity=3,
        )
        assert isinstance(opened, Opened)

        assert (await opened.session.join(8)).status is MembershipStatus.JOINED

        # Checkpointed by the join itself, with no maintenance sweep in between.
        payload = (await store.list())[0].record_payload
        raw = json.loads(payload)
        assert raw["protocol"] == DurableSessionCodec.protocol
        assert {"state", "address"} <= raw["message_roots"][0].keys()
        assert "snapshot" not in raw["message_roots"][0]
        assert "locator" not in raw["message_roots"][0]
        record = DurableSessionCodec.loads(payload)
        assert record.members == frozenset({7, 8})
        assert record.capacity == 3
        assert record.protocol == DurableSessionCodec.protocol
        tasks.cancel_scope.cancel()

    async with anyio.create_task_group() as tasks:
        second = runtime(store, FakeFrontend())
        report = await tasks.start(second.run)

        assert len(report.restored) == 1
        recovered = next(iter(second.sessions.active()))
        assert recovered.members == frozenset({7, 8})
        assert recovered.capacity == 3
        assert recovered.remaining_capacity == 1
        tasks.cancel_scope.cancel()


async def test_a_recovered_attachment_actor_is_attributed_but_not_a_member() -> None:
    store = MemorySessionStore()
    key = SessionKey.guild("counter", 5)

    async with anyio.create_task_group() as tasks:
        first = runtime(store, FakeFrontend())
        await tasks.start(first.run)
        message_root = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)
        opened = await first.open(
            message_root, delivered_to(message_harness(message_id=99)), recipe="counter", key=key, actor_id=7
        )
        assert isinstance(opened, Opened)
        child = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)
        await opened.session.attach(child, delivered_to(message_harness(message_id=100)), recipe="counter", actor_id=8)
        tasks.cancel_scope.cancel()

    async with anyio.create_task_group() as tasks:
        second = runtime(store, FakeFrontend())
        report = await tasks.start(second.run)

        assert len(report.restored) == 1
        recovered = next(iter(second.sessions.active()))
        assert recovered.members == frozenset({7})
        assert recovered.participants == frozenset({7, 8})
        tasks.cancel_scope.cancel()


async def test_a_membership_checkpoint_that_loses_the_claim_finishes_without_deadlocking() -> None:
    store = MemorySessionStore()
    durable = runtime(store, FakeFrontend())

    async with anyio.create_task_group() as tasks:
        await tasks.start(durable.run)
        _, opened = await open_counter(durable)
        assert isinstance(opened, Opened)
        # The claim is gone, so the checkpoint the join triggers loses it — and losing it
        # finishes the session, which needs the lifecycle lock the join has released.
        store.save = _fenced_out  # type: ignore[method-assign]

        with anyio.fail_after(1):
            result = await opened.session.join(8)

        assert result.status is MembershipStatus.JOINED
        assert opened.session.root.finished
        tasks.cancel_scope.cancel()


async def test_a_failed_membership_checkpoint_leaves_the_session_dirty_and_usable() -> None:
    store = MemorySessionStore()
    durable = runtime(store, FakeFrontend())

    async with anyio.create_task_group() as tasks:
        await tasks.start(durable.run)
        _, opened = await open_counter(durable)
        assert isinstance(opened, Opened)
        session = opened.session
        assert isinstance(session, DurableSession)

        broken = store.save
        store.save = _raising  # type: ignore[method-assign]
        try:
            result = await session.join(8)
        finally:
            store.save = broken  # type: ignore[method-assign]

        assert result.status is MembershipStatus.JOINED
        assert session.members == frozenset({7, 8})
        initial_health = session.health
        assert initial_health is DurabilityHealth.CHECKPOINT_PENDING

        await durable.flush()
        record = DurableSessionCodec.loads((await store.list())[0].record_payload)
        assert record.members == frozenset({7, 8})
        assert session.health is DurabilityHealth.HEALTHY
        tasks.cancel_scope.cancel()


async def _raising(*args: object, **kwargs: object) -> bool:
    message = "store is unavailable"
    raise RuntimeError(message)


async def _fenced_out(*args: object, **kwargs: object) -> bool:
    return False


async def test_a_record_without_membership_is_refused() -> None:
    store = MemorySessionStore()

    async with anyio.create_task_group() as tasks:
        first = runtime(store, FakeFrontend())
        await tasks.start(first.run)
        _, opened = await open_counter(first)
        assert isinstance(opened, Opened)
        tasks.cancel_scope.cancel()

    stored = (await store.list())[0]
    record = json.loads(stored.record_payload)
    del record["members"]
    store._records[stored.key] = SessionRecord(stored.key, stored.scope, stored.snapshot_payload, json.dumps(record))

    async with anyio.create_task_group() as tasks:
        second = runtime(store, FakeFrontend())
        report = await tasks.start(second.run)

        assert len(report.incompatible) == 1
        tasks.cancel_scope.cancel()


async def test_a_snapshot_disagreeing_with_its_record_is_refused() -> None:
    store = MemorySessionStore()

    async with anyio.create_task_group() as tasks:
        first = runtime(store, FakeFrontend())
        await tasks.start(first.run)
        _, opened = await open_counter(first)
        assert isinstance(opened, Opened)
        tasks.cancel_scope.cancel()

    stored = (await store.list())[0]
    snapshot = json.loads(stored.snapshot_payload)
    snapshot["members"] = [7, 8]
    store._records[stored.key] = SessionRecord(stored.key, stored.scope, json.dumps(snapshot), stored.record_payload)

    async with anyio.create_task_group() as tasks:
        second = runtime(store, FakeFrontend())
        report = await tasks.start(second.run)

        assert len(report.incompatible) == 1
        assert "does not match" in report.incompatible[0].reason
        tasks.cancel_scope.cancel()


async def test_a_durable_quota_survives_recovery() -> None:
    store = MemorySessionStore()
    key = SessionKey.guild("game", 5)

    async with anyio.create_task_group() as tasks:
        first = runtime(store, FakeFrontend())
        await tasks.start(first.run)
        opened = await first.open(
            squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None),
            delivered_to(message_harness(message_id=99)),
            recipe="counter",
            key=key,
            actor_id=7,
            quota=1,
            domain="game",
        )
        assert isinstance(opened, Opened)
        record = DurableSessionCodec.loads((await store.list())[0].record_payload)
        assert record.quota == 1
        assert record.domain == "game"
        tasks.cancel_scope.cancel()

    async with anyio.create_task_group() as tasks:
        second = runtime(store, FakeFrontend())
        report = await tasks.start(second.run)

        assert len(report.restored) == 1
        recovered = next(iter(second.sessions.active()))
        assert recovered.quota == 1
        assert recovered.domain == "game"
        # The recovered session counts, so the same user cannot open a second game.
        blocked = await second.open(
            squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None),
            delivered_to(message_harness(message_id=100)),
            recipe="counter",
            key=SessionKey.guild("game", 6),
            actor_id=7,
            quota=1,
            domain="game",
        )
        assert isinstance(blocked, Rejected)
        assert blocked.reason is RejectionReason.QUOTA_REACHED
        tasks.cancel_scope.cancel()


async def test_attaching_a_durable_session_without_a_recipe_is_refused_not_raised() -> None:
    """Callers using the base Session interface may omit the durable recipe.

    The durable implementation must return RECIPE_REQUIRED for that call, so callers such
    as SessionSpec.attach can handle it as an admission refusal.
    """
    store = MemorySessionStore()
    durable = runtime(store, FakeFrontend())

    async with anyio.create_task_group() as tasks:
        await tasks.start(durable.run)
        _, opened = await open_counter(durable, message_id=1)
        assert isinstance(opened, Opened)
        session: Session = opened.session
        child = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)

        refused = await session.attach(child, delivered_to(message_harness(message_id=2)), actor_id=8)

        assert isinstance(refused, Rejected)
        assert refused.reason is RejectionReason.RECIPE_REQUIRED
        tasks.cancel_scope.cancel()


async def test_cancellation_releases_claims_through_an_asynchronous_store() -> None:
    class AsyncStore(MemorySessionStore):
        @override
        async def release(self, token: ClaimToken) -> bool:
            await anyio.lowlevel.checkpoint()
            return await super().release(token)

    store = AsyncStore()
    first = runtime(store, FakeFrontend())
    opened = None
    async with anyio.create_task_group() as tasks:
        await tasks.start(first.run)
        _, opened = await open_counter(first)
        assert isinstance(opened, Opened)
        tasks.cancel_scope.cancel()

    assert isinstance(opened, Opened)
    assert opened.session._durable_runtime is None
    assert not first.snapshot().running
    second = runtime(store, FakeFrontend())
    async with anyio.create_task_group() as tasks:
        report = await tasks.start(second.run)
        assert len(report.restored) == 1
        assert not report.claimed_elsewhere
        tasks.cancel_scope.cancel()


async def _saved_counter(store: MemorySessionStore) -> str:
    record_id: str | None = None
    first = runtime(store, FakeFrontend())
    async with anyio.create_task_group() as tasks:
        await tasks.start(first.run)
        _, opened = await open_counter(first)
        assert isinstance(opened, Opened)
        record_id = opened.session.id
        tasks.cancel_scope.cancel()
    assert record_id is not None
    return record_id


async def test_recovery_loads_after_claim_and_skips_a_live_session() -> None:
    class StaleListing(MemorySessionStore):
        @override
        async def list(self) -> tuple[SessionRecord, ...]:
            return tuple(replace(row, record_payload="{") for row in await super().list())

    store = StaleListing()
    record_id = await _saved_counter(store)
    second = runtime(store, FakeFrontend())
    async with anyio.create_task_group() as tasks:
        report = await tasks.start(second.run)
        assert [item.record_key for item in report.restored] == [record_id]
        (restored,) = second.sessions.active()
        assert not (await second.recover()).restored
        assert tuple(second.sessions.active()) == (restored,)
        assert isinstance(restored, DurableSession)
        await restored.join(11)
        row = await store.load(record_id)
        assert row is not None
        assert DurableSessionCodec.loads(row.record_payload).members == {7, 11}
        tasks.cancel_scope.cancel()


async def test_cancelled_recovery_closes_staged_roots_and_releases_the_claim() -> None:
    staged: list[RecoveredBinding] = []
    connected = anyio.Event()

    class PausedFrontend(FakeFrontend):
        @override
        async def reconnect(self, bindings: Sequence[RecoveredBinding]):
            result = await super().reconnect(bindings)
            staged.extend(bindings)
            connected.set()
            await anyio.sleep_forever()
            return result

    store = MemorySessionStore()
    record_id = await _saved_counter(store)
    second = runtime(store, PausedFrontend())
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(second.run)
        await connected.wait()
        tasks.cancel_scope.cancel()
    assert staged and all(binding.message_root.finished for binding in staged)
    assert not tuple(second.sessions.active())
    assert await store.claim(record_id, "next-owner", 60) is not None


async def test_recovery_drops_staged_roots_if_the_claim_expires_at_discord() -> None:
    now = 100.0
    staged: list[RecoveredBinding] = []

    class SlowFrontend(FakeFrontend):
        @override
        async def reconnect(self, bindings: Sequence[RecoveredBinding]):
            nonlocal now
            staged.extend(bindings)
            result = await super().reconnect(bindings)
            now += 10
            return result

    store = MemorySessionStore(clock=lambda: now)
    record_id = await _saved_counter(store)
    second = runtime(store, SlowFrontend())
    async with anyio.create_task_group() as tasks:
        report = await tasks.start(second.run)
        assert [item.record_key for item in report.claimed_elsewhere] == [record_id]
        assert not report.restored
        assert not tuple(second.sessions.active())
        assert staged and all(binding.message_root.finished for binding in staged)
        tasks.cancel_scope.cancel()


@pytest.mark.parametrize("at_startup", [False, True])
async def test_live_and_reconnecting_claims_are_renewed_during_slow_recovery(at_startup: bool) -> None:
    pause = Pause()
    renewals: set[str] = set()
    keepalive = anyio.Event()

    class Store(MemorySessionStore):
        hide_second = False

        @override
        async def list(self) -> tuple[SessionRecord, ...]:
            rows = await super().list()
            return rows[:1] if self.hide_second else rows

        @override
        async def renew(self, token: ClaimToken, lease_seconds: float) -> bool:
            if pause.entered.is_set():
                renewals.add(token.key)
                if len(renewals) == 2:
                    keepalive.set()
            return await super().renew(token, lease_seconds)

    class Frontend(FakeFrontend):
        count = 0

        @override
        async def reconnect(self, bindings: Sequence[RecoveredBinding]):
            self.count += 1
            if self.count == 2:
                await pause()
            return await super().reconnect(bindings)

    store = Store()
    writer = runtime(store, FakeFrontend())
    async with anyio.create_task_group() as tasks:
        await tasks.start(writer.run)
        for key in ("first", "second"):
            _, opened = await open_counter(writer, key=SessionKey.user(key, 7))
            assert isinstance(opened, Opened)
        tasks.cancel_scope.cancel()

    reader = runtime(store, Frontend())
    async with anyio.create_task_group() as tasks:
        if at_startup:
            tasks.start_soon(reader.run)
        else:
            store.hide_second = True
            assert len((await tasks.start(reader.run)).restored) == 1
            store.hide_second = False
            tasks.start_soon(reader.recover)
        with anyio.fail_after(2):
            await pause.entered.wait()
            await keepalive.wait()
        pause.release.set()
        tasks.cancel_scope.cancel()


async def test_stopping_runtime_cancels_external_recovery_before_releasing_claims() -> None:
    record_id: str | None = None
    store = MemorySessionStore()
    pause = Pause()
    roots: list[RecoveredBinding] = []

    class Frontend(FakeFrontend):
        @override
        async def reconnect(self, bindings: Sequence[RecoveredBinding]):
            roots.extend(bindings)
            await pause()
            return await super().reconnect(bindings)

    reader = runtime(store, Frontend())
    done = anyio.Event()

    async def recover() -> None:
        with pytest.raises(RuntimeError, match="stopped during recovery"):
            await reader.recover()
        done.set()

    async with anyio.create_task_group() as caller:
        async with anyio.create_task_group() as supervisor:
            await supervisor.start(reader.run)
            record_id = await _saved_counter(store)
            caller.start_soon(recover)
            await pause.entered.wait()
            supervisor.cancel_scope.cancel()
        with anyio.fail_after(2):
            await done.wait()
        assert roots and roots[0].message_root.finished
        assert not reader.snapshot().active
        assert record_id is not None
        assert await store.claim(record_id, "replacement", 10) is not None


async def test_late_finish_cannot_delete_a_new_owner_of_the_same_record() -> None:
    old: Session | None = None
    store = MemorySessionStore()
    host = runtime(store, FakeFrontend())
    async with anyio.create_task_group() as tasks:
        await tasks.start(host.run)
        _, opened = await open_counter(host)
        assert isinstance(opened, Opened)
        old = opened.session
        tasks.cancel_scope.cancel()
    async with anyio.create_task_group() as tasks:
        report = await tasks.start(host.run)
        assert old is not None
        assert [item.record_key for item in report.restored] == [old.id]
        await old.finish()
        assert await store.load(old.id) is not None
        assert [record_id for record_id, _, _ in host.snapshot().active] == [old.id]
        tasks.cancel_scope.cancel()


async def test_stopped_admission_cannot_publish_into_a_restarted_supervisor() -> None:
    store = MemorySessionStore()
    pause = Pause()

    class Frontend(FakeFrontend):
        @override
        async def promote(self, message_root: squid_ui.ext.discord.MessageRoot, result: DeliveryResult):
            await pause()
            return await super().promote(message_root, result)

    host = runtime(store, Frontend())
    root = squid_ui.ext.discord.MessageRoot(Counter(), access=Everyone(), timeout=None)

    async def open_session() -> None:
        with pytest.raises(RuntimeError, match="stopped during admission"):
            await host.open(root, delivered_to(message_harness()), recipe="counter", key=SessionKey.user("test", 7))

    async with anyio.create_task_group() as caller:
        async with anyio.create_task_group() as first:
            await first.start(host.run)
            caller.start_soon(open_session)
            await pause.entered.wait()
            first.cancel_scope.cancel()
        async with anyio.create_task_group() as second:
            await second.start(host.run)
            pause.release.set()
            with anyio.fail_after(2):
                await root.wait()
            assert not host.snapshot().active
            assert not tuple(host.sessions.active())
            assert not await store.list()
            second.cancel_scope.cancel()


async def test_cancelled_membership_checkpoint_stays_queued_for_maintenance(monkeypatch: pytest.MonkeyPatch) -> None:
    store = MemorySessionStore()
    durable = runtime(store, FakeFrontend())
    pause = Pause()
    save = store.save

    async def paused_save(token: ClaimToken, snapshot_payload: str, record_payload: str) -> bool:
        await pause()
        return await save(token, snapshot_payload, record_payload)

    async with anyio.create_task_group() as tasks:
        await tasks.start(durable.run)
        _, opened = await open_counter(durable)
        assert isinstance(opened, Opened)
        with monkeypatch.context() as patch:
            patch.setattr(store, "save", paused_save)
            async with anyio.create_task_group() as membership:
                membership.start_soon(opened.session.join, 11)
                await pause.entered.wait()
                membership.cancel_scope.cancel()
        pause.release.set()
        await durable.flush()
        saved = await store.load(opened.session.id)
        assert saved is not None
        assert DurableSessionCodec.loads(saved.record_payload).members == {7, 11}
        tasks.cancel_scope.cancel()
