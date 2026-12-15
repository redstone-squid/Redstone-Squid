"""Durable UI sessions checkpoint their message-root trees and recover them in a later runtime.

Tests share an in-memory store across runtime instances to exercise claims, replacement,
membership, and recovery. FakeFrontend supplies message harnesses instead of Discord network I/O.
"""

import asyncio
import json
import time
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import override

import anyio
import pytest

import squid_ui as ui
import squid_ui.ext.discord
from squid_storage import ClaimToken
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
    Missing,
    NotDurable,
    Promoted,
    Reconnected,
    RecoveredBinding,
    Unreachable,
)
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.sessions import (
    MembershipStatus,
    Opened,
    OpenResult,
    Rejected,
    RejectionReason,
    Session,
)
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import delivered_to, message_harness


class Counter(ui.Component[ComponentsV2Target]):
    count: int = ui.state(0, persist=True)

    @override
    def render(self):
        return Text(f"count {self.count}")


class HiddenDraft(ui.Component[ComponentsV2Target]):
    advanced: bool = ui.state(False, persist=True)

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
