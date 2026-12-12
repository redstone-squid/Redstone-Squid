"""Contract tests for the Postgres topic bridge and portable addresses."""

from collections.abc import Callable
from functools import partial
from typing import Any, cast

import anyio
import pytest

from squid_reactivity.topics import LocalTopicBus, TopicBus, TopicName
from squid_ui.ext.discord.durability import PostgresTopicBridge


class FakeConnection:
    def __init__(self, server: FakePostgres) -> None:
        self.server = server
        self.terminations: list[Callable[..., None]] = []

    async def add_listener(self, channel: str, callback: Callable[..., None]) -> None:
        self.server.listeners.append((channel, callback))

    def add_termination_listener(self, callback: Callable[..., None]) -> None:
        self.terminations.append(callback)

    async def execute(self, query: str, *arguments: str) -> None:
        assert "pg_notify" in query
        channel, payload = arguments
        self.server.notify(channel, payload)


class _Acquire:
    def __init__(self, server: FakePostgres) -> None:
        self.server = server

    async def __aenter__(self) -> FakeConnection:
        connection = FakeConnection(self.server)
        self.server.connections.append(connection)
        return connection

    async def __aexit__(self, *exception: object) -> None:
        return None


class FakePostgres:
    """One in-memory NOTIFY channel, delivered to every listener including the sender."""

    def __init__(self) -> None:
        self.listeners: list[tuple[str, Callable[..., None]]] = []
        self.connections: list[FakeConnection] = []
        self.sent: list[tuple[str, str]] = []

    def notify(self, channel: str, payload: str) -> None:
        self.sent.append((channel, payload))
        for listening, callback in tuple(self.listeners):
            if listening == channel:
                callback(None, 1, channel, payload)

    def terminate(self) -> None:
        """Drop every connection the way a restarted server would."""
        self.listeners.clear()
        dropped, self.connections = self.connections, []
        for connection in dropped:
            for callback in connection.terminations:
                callback(connection)

    async def execute(self, query: str, *arguments: str) -> None:
        assert "pg_notify" in query
        channel, payload = arguments
        self.notify(channel, payload)

    def acquire(self) -> _Acquire:
        return _Acquire(self)


def _bridge(server: FakePostgres, bus: TopicBus, **options: Any) -> PostgresTopicBridge:
    return PostgresTopicBridge(cast(Any, server), bus, **options)


async def _until(predicate: Callable[[], bool]) -> None:
    with anyio.fail_after(2):
        while not predicate():
            await anyio.sleep(0)


async def _flush(bridge: PostgresTopicBridge) -> None:
    """Wait until the bridge has finished processing its queued notifications."""
    with anyio.fail_after(2):
        await bridge._queue.join()


async def test_two_processes_see_each_others_publish_exactly_once() -> None:
    server = FakePostgres()
    here, there = LocalTopicBus(), LocalTopicBus()
    seen_here: list[TopicName] = []
    seen_there: list[TopicName] = []

    def record(into: list[TopicName], topic: TopicName) -> None:
        into.append(topic)

    here.subscribe(TopicName("build", "42"), partial(record, seen_here))
    there.subscribe(TopicName("build", "42"), partial(record, seen_there))
    bridge_here = _bridge(server, here)
    bridge_there = _bridge(server, there)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(bridge_here.run)
        tasks.start_soon(bridge_there.run)
        await _until(lambda: len(server.listeners) == 2)
        bridge_here.publish(TopicName("build", "42"))
        await _flush(bridge_here)
        tasks.cancel_scope.cancel()

    assert seen_here == [TopicName("build", "42")]
    assert seen_there == [TopicName("build", "42")]
    assert bridge_there.snapshot().received == 1
    assert bridge_here.snapshot().ignored == 1


async def test_publish_in_rejects_an_unencodable_topic_before_notifying() -> None:
    class NoCodec:
        def encode(self, topic: TopicName) -> str | None:
            del topic
            return None

        def decode(self, payload: str) -> TopicName | None:
            del payload
            return None

    server = FakePostgres()
    bridge = _bridge(server, LocalTopicBus(), codec=NoCodec())

    with pytest.raises(ValueError, match="cannot be carried"):
        await bridge.publish_in(cast(Any, FakeConnection(server)), TopicName("build", "42"))

    assert server.sent == []


async def test_reconnect_republishes_through_on_resync() -> None:
    server = FakePostgres()
    resyncs = 0

    async def on_resync() -> None:
        nonlocal resyncs
        resyncs += 1

    bridge = _bridge(server, LocalTopicBus(), on_resync=on_resync, reconnect_seconds=0.0)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(bridge.run)
        await _until(lambda: resyncs == 1)
        server.terminate()
        await _until(lambda: resyncs == 2)
        tasks.cancel_scope.cancel()

    assert len(server.listeners) == 1


async def test_a_malformed_payload_is_counted_rather_than_published() -> None:
    server = FakePostgres()
    bus = LocalTopicBus()
    bridge = _bridge(server, bus)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(bridge.run)
        await _until(lambda: len(server.listeners) == 1)
        server.notify(bridge.channel, "no-separator-here")
        tasks.cancel_scope.cancel()

    assert bridge.snapshot().undecodable == 1
    assert bus.snapshot().queued == 0


# --- Addresses ----------------------------------------------------------------------------
