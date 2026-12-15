"""Bridge topic buses across processes using PostgreSQL notifications."""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Protocol

import anyio
from anyio.abc import TaskStatus

from squid_reactivity.topics import DelimitedTopicCodec, TopicBus, TopicCodec, TopicName
from squid_storage.backends._asyncpg import Pool

logger = logging.getLogger(__name__)


class _NotifyConnection(Protocol):
    """The small asyncpg connection surface needed for transactional notifications."""

    async def execute(self, query: str, *args: object) -> object: ...


_DEFAULT_TOPIC_CHANNEL = "squid_topics"
_ORIGIN_SEPARATOR = ":"
_NORMAL_DELIVERY = "normal"
_TRANSACTION_DELIVERY = "transaction"
_MAX_CHANNEL_BYTES = 63
_MAX_NOTIFY_BYTES = 7999


def _fits_notify(value: str, limit: int) -> bool:
    # PostgreSQL text rejects NUL even in otherwise valid UTF-8.
    if len(value) > limit or "\0" in value:
        return False
    try:
        return len(value.encode()) <= limit
    except UnicodeEncodeError:
        return False


@dataclass(frozen=True, slots=True)
class TopicBridgeSnapshot:
    """Diagnostic counters for this bridge instance.

    `published` counts addresses passed to publish, including unencodable
    (`local_only`) and duplicate queued (`coalesced`) addresses. The current
    backlog is `queued`, plus one if `in_flight`. Queue drops and failed or
    cancelled background sends count as `undelivered`.

    `notified` counts successful pg_notify calls from both the sender and
    publish_in, including calls later rolled back. It does not confirm delivery.
    """

    origin: str
    channel: str
    published: int
    local_only: int
    coalesced: int
    queued: int
    in_flight: bool
    notified: int
    undelivered: int
    received: int
    ignored: int
    undecodable: int


class PostgresTopicBridge:
    """Carry topic addresses between processes over PostgreSQL LISTEN/NOTIFY.

    Hosts publish through the bridge to reach other processes; publishing directly on
    the local bus stays local. Incoming notifications publish on that bus without
    being sent out again, so peers do not echo one another indefinitely.
    Payloads identify topics, not application state; subscribers re-read their source
    of truth. Delivery is best effort: queue overflow, send failure, or disconnected
    listeners can lose notifications, so consumers need another way to resynchronize.

    Args:
        pool: Caller-owned asyncpg pool. The listener reserves one connection while
            connected; sending requires another available connection.
        bus: Local bus receiving this host's publishes and accepted notifications.
        codec: TopicName address encoding, defaulting to kind:key. Cell addresses stay local.
        channel: PostgreSQL channel shared by the participating processes.
        on_resync: Awaited after LISTEN succeeds on each connection, before the listener
            is marked ready, to refresh state after potentially missed notifications.
        reconnect_seconds: Delay before rebuilding a lost listener connection.
        queue_size: Maximum outbound notifications queued while the sender is busy or stopped.
        origin: Identity used to suppress echoes of immediate local publishes. Transactional
            publishes keep their own echo so local delivery also waits for commit.
            Defaults to a fresh UUID; use a distinct identity for each bridge.
    """

    def __init__(
        self,
        pool: Pool,
        bus: TopicBus,
        codec: TopicCodec | None = None,
        *,
        channel: str = _DEFAULT_TOPIC_CHANNEL,
        on_resync: Callable[[], Awaitable[None]] | None = None,
        reconnect_seconds: float = 5.0,
        queue_size: int = 1024,
        origin: str | None = None,
    ) -> None:
        if not channel or not _fits_notify(channel, _MAX_CHANNEL_BYTES):
            message = f"topic bridge channel must be a valid name of 1-{_MAX_CHANNEL_BYTES} UTF-8 bytes"
            raise ValueError(message)
        if queue_size < 1:
            message = "topic bridge queue size must be at least one"
            raise ValueError(message)
        if origin is not None and (not origin or _ORIGIN_SEPARATOR in origin):
            message = f"topic bridge origin must be nonempty and cannot contain {_ORIGIN_SEPARATOR!r}"
            raise ValueError(message)
        # Reserve two separators and at least one topic byte in the longer transaction envelope.
        if origin and not _fits_notify(origin, _MAX_NOTIFY_BYTES - len(_TRANSACTION_DELIVERY) - 3):
            message = "topic bridge origin must leave space for a valid UTF-8 notification"
            raise ValueError(message)
        self.pool = pool
        self.bus = bus
        self.codec: TopicCodec = DelimitedTopicCodec() if codec is None else codec
        self.channel = channel
        self.on_resync = on_resync
        self.reconnect_seconds = reconnect_seconds
        self.origin = origin or uuid.uuid4().hex
        self._queue: asyncio.Queue[str] = asyncio.Queue(maxsize=queue_size)
        self._pending: set[str] = set()
        self._listener_ready: asyncio.Event | None = None
        self._published = 0
        self._local_only = 0
        self._coalesced = 0
        self._in_flight = False
        self._notified = 0
        self._undelivered = 0
        self._received = 0
        self._ignored = 0
        self._undecodable = 0

    def publish(self, *addresses: TopicName) -> None:
        """Publish locally now and queue encodable topics for best-effort remote delivery.

        Identical payloads coalesce while queued; a full queue drops the remote notification.
        Queued notifications wait for run if the sender is stopped. Sending uses the bridge's
        connection and is not ordered with an uncommitted application write; use publish_in
        when delivery must wait for that transaction.
        """
        self.bus.publish(*addresses)
        for address in addresses:
            self._published += 1
            payload = self._wire_payload(address, _NORMAL_DELIVERY)
            if payload is None:
                self._local_only += 1
                continue
            if payload in self._pending:
                self._coalesced += 1
                continue
            try:
                self._queue.put_nowait(payload)
            except asyncio.QueueFull:
                self._undelivered += 1
                logger.warning("topic bridge outbound queue is full; dropped a notification for %r", address)
                continue
            self._pending.add(payload)

    async def publish_in(self, connection: _NotifyConnection, topic: TopicName) -> None:
        """Notify through the supplied connection, delivering locally through the listener too.

        Await `tasks.start(bridge.run)` before acquiring a connection. With an active
        transaction, delivery waits for commit and rollback suppresses it. Without one,
        the statement commits immediately.

        Raises:
            RuntimeError: If the listener is not ready. Retry after releasing the connection.
            ValueError: If the topic cannot be encoded within the NOTIFY payload limit.
        """
        payload = self._wire_payload(topic, _TRANSACTION_DELIVERY)
        if payload is None:
            message = f"topic {topic!r} cannot be carried over PostgreSQL NOTIFY"
            raise ValueError(message)
        ready = self._listener_ready
        # Waiting while holding a connection can exhaust the pool needed for reconnect.
        if ready is None or not ready.is_set():
            message = "publish_in() requires a ready listener. Release the connection before retrying."
            raise RuntimeError(message)
        await connection.execute("SELECT pg_notify($1, $2)", self.channel, payload)
        self._notified += 1

    def _wire_payload(self, topic: TopicName, delivery: str) -> str | None:
        """Return a tagged wire payload, or `None` when the topic cannot be carried."""
        encoded = self.codec.encode(topic)
        if encoded is None:
            return None
        payload = f"{self.origin}{_ORIGIN_SEPARATOR}{delivery}{_ORIGIN_SEPARATOR}{encoded}"
        if not _fits_notify(payload, _MAX_NOTIFY_BYTES):
            logger.warning("topic bridge payload cannot fit in a valid PostgreSQL notification")
            return None
        return payload

    async def run(self, *, task_status: TaskStatus[None] = anyio.TASK_STATUS_IGNORED) -> None:
        """Own the listener and sender until the host cancels this coroutine.

        Use `await tasks.start(bridge.run)` to wait for LISTEN and the first resync.
        Cancellation leaves the pool open and may discard unsent notifications.
        """
        if self._listener_ready is not None:
            message = "topic bridge is already running"
            raise RuntimeError(message)
        ready = self._listener_ready = asyncio.Event()
        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(self._listen, ready)
                tasks.start_soon(self._send)
                while not ready.is_set():
                    await ready.wait()
                task_status.started()
        finally:
            self._listener_ready = None

    def snapshot(self) -> TopicBridgeSnapshot:
        """Return outbound, inbound, and rejection counters for this process."""
        return TopicBridgeSnapshot(
            origin=self.origin,
            channel=self.channel,
            published=self._published,
            local_only=self._local_only,
            coalesced=self._coalesced,
            queued=self._queue.qsize(),
            in_flight=self._in_flight,
            notified=self._notified,
            undelivered=self._undelivered,
            received=self._received,
            ignored=self._ignored,
            undecodable=self._undecodable,
        )

    async def _listen(self, ready: asyncio.Event) -> None:
        while True:
            try:
                async with self.pool.acquire() as connection:
                    disconnected = asyncio.Event()

                    def terminated(_connection: object, event: asyncio.Event = disconnected) -> None:
                        ready.clear()
                        event.set()

                    await connection.add_listener(self.channel, self._notified_by)
                    try:
                        connection.add_termination_listener(terminated)
                        # LISTEN first so a resync cannot miss updates made during its reads.
                        if self.on_resync is not None:
                            await self.on_resync()
                        if not disconnected.is_set():
                            ready.set()
                            await disconnected.wait()
                        logger.warning("topic bridge listener on %r disconnected; reconnecting", self.channel)
                    finally:
                        ready.clear()
                        # A healthy connection returns to the pool on cancellation.
                        with anyio.move_on_after(1.0, shield=True), suppress(Exception):
                            connection.remove_termination_listener(terminated)
                            await connection.remove_listener(self.channel, self._notified_by)
            except Exception:
                logger.exception("topic bridge listener on %r failed; reconnecting", self.channel)
            await anyio.sleep(self.reconnect_seconds)

    async def _send(self) -> None:
        while True:
            payload = await self._queue.get()
            self._pending.discard(payload)
            self._in_flight = True
            try:
                await self.pool.execute("SELECT pg_notify($1, $2)", self.channel, payload)
            except anyio.get_cancelled_exc_class():
                self._undelivered += 1
                raise
            except Exception:
                self._undelivered += 1
                logger.exception("topic bridge could not notify %r", self.channel)
            else:
                self._notified += 1
            finally:
                self._in_flight = False
                self._queue.task_done()

    def _notified_by(self, _connection: object, _process_id: int, _channel: str, payload: str) -> None:
        """Republish an accepted notification on the local event loop, including transaction echoes."""
        origin, separator, remainder = payload.partition(_ORIGIN_SEPARATOR)
        if not origin or not separator:
            self._undecodable += 1
            logger.warning("topic bridge received an unattributed payload on %r", self.channel)
            return
        delivery, separator, encoded = remainder.partition(_ORIGIN_SEPARATOR)
        if not separator or delivery not in {_NORMAL_DELIVERY, _TRANSACTION_DELIVERY}:
            self._undecodable += 1
            logger.debug("topic bridge received an unknown delivery mode from %s", origin)
            return
        if origin == self.origin and delivery == _NORMAL_DELIVERY:
            self._ignored += 1
            return
        topic = self.codec.decode(encoded)
        if topic is None:
            self._undecodable += 1
            logger.debug("topic bridge could not decode %r from %s", encoded, origin)
            return
        self._received += 1
        self.bus.publish(topic)
