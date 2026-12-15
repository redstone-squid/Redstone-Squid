"""Track named dependencies and publish changes through a synchronous topic bus."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, override, runtime_checkable
from weakref import ReferenceType, ref

from squid_reactivity._cells import CellAddress, _Version
from squid_reactivity._runtime import _runtime

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TopicName:
    """A portable topic name identified by a kind and key, such as ``build:123``."""

    kind: str
    key: str

    @override
    def __str__(self) -> str:
        return f"{self.kind}:{self.key}"


class Topic(_Version):
    """A named reactive dependency owned by one bus.

    Obtain topics through bus.topic(). Looking up a topic does not track a read;
    watch() does. Each topic retains its bus.
    """

    __slots__ = ("__weakref__", "_bus", "_name")

    def __init__(self, bus: TopicBus, name: TopicName) -> None:
        super().__init__()
        self._bus = bus
        self._name = name

    @property
    @override
    def address(self) -> Topic:
        return self

    @property
    def name(self) -> TopicName:
        """The name under which the bus tracks this handle's version."""
        return self._name

    @property
    def _trace_label(self) -> str:
        return type(self).__name__

    def watch(self) -> None:
        """Track invalidation without adding a transaction commit precondition."""
        self._track()

    def publish(self) -> None:
        """Invalidate this dependency and notify subscribers synchronously."""
        self._bus.publish(self.name)

    def subscribe(self, callback: Callable[[Topic], None]) -> Callable[[], None]:
        """Subscribe to this handle until the returned callable is called."""
        return self._bus.subscribe(self.name, lambda _: callback(self))

    @override
    def __str__(self) -> str:
        return str(self.name)


type DependencyAddress = Topic | CellAddress
"""A resolved dependency that carries its notification source."""

type Subscriber = Callable[[TopicName], None]
type SubscriberErrorHandler = Callable[[TopicName, Subscriber, Exception], None]


def watch(*topics: Topic) -> None:
    """Record topic dependencies in the active capture scope."""
    for topic in topics:
        topic.watch()


@runtime_checkable
class TopicBus(Protocol):
    """Publish notifications that external dependencies may have changed.

    Reactive objects notify consumers directly. Applications use topics for changes
    outside reactive fields, such as database updates, files, or remote events.

    Each bus owns its topic handles and advances their tracked versions before notifying
    subscribers, even when no subscribers are present. Scheduling, coalescing, durability,
    and transport bridges are outside this protocol.
    """

    __slots__ = ()

    def topic(self, kind: str, key: str) -> Topic: ...

    def subscribe(self, address: TopicName, callback: Subscriber) -> Callable[[], None]: ...

    def publish(self, *addresses: TopicName) -> None: ...


@dataclass(frozen=True, slots=True)
class SubscriptionStats:
    """Delivery counts for one address. Queue counts are zero on a synchronous bus."""

    topic: TopicName
    subscribers: int
    queued: bool = False
    in_flight: bool = False
    delivered: int = 0
    failed: int = 0


@dataclass(frozen=True, slots=True)
class TopicBusStats:
    """Delivery counts for addresses that still have subscriptions."""

    topics: tuple[SubscriptionStats, ...]
    queued: int = 0
    in_flight: int = 0
    delivered: int = 0
    failed: int = 0


@dataclass(slots=True)
class _AddressState:
    subscriptions: dict[object, Subscriber]
    delivered: int = 0
    failed: int = 0


def _log_subscriber_error(address: TopicName, callback: Subscriber, error: Exception) -> None:
    logger.error(
        "topic subscriber failed for %r (%s)",
        address,
        _callback_name(callback),
        exc_info=(type(error), error, error.__traceback__),
    )


class LocalTopicBus(TopicBus):
    """Notify subscribers synchronously in registration order.

    Callbacks receive the address once all published versions have advanced.
    Subscriptions added during delivery wait for the next publication. Those
    removed before their turn are skipped. An ordinary callback exception is
    reported without stopping later callbacks.
    """

    def __init__(self, *, on_subscriber_error: SubscriberErrorHandler = _log_subscriber_error) -> None:
        self._on_subscriber_error = on_subscriber_error
        self._addresses: dict[TopicName, _AddressState] = {}
        self._snapshot_marker: object | None = None
        self._topics: dict[TopicName, ReferenceType[Topic]] = {}

    @override
    def topic(self, kind: str, key: str) -> Topic:
        """Return this bus's handle for a portable name, without tracking a read.

        Unused handles are collected once no reader, observation, or subscription
        retains them. Publishing an unwatched name does not allocate a handle.
        """
        name = TopicName(kind, key)
        handles = self._topics
        if (reference := handles.get(name)) is not None and (current := reference()) is not None:
            return current

        def discard(expired: ReferenceType[Topic]) -> None:
            if handles.get(name) is expired:
                del handles[name]

        # Allocation can run a finalizer that requests this very topic.
        # Install the complete weak reference in one dictionary operation.
        handle = Topic(self, name)
        candidate = ref(handle, discard)
        if (current := handles.setdefault(name, candidate)()) is not None:
            return current
        # A collected handle's cleanup may still be pending.
        handles[name] = candidate
        return handle

    @override
    def subscribe(self, address: TopicName, callback: Subscriber) -> Callable[[], None]:
        if not isinstance(address, TopicName):
            msg = "bus subscriptions require a TopicName"
            raise TypeError(msg)
        token = object()
        state = self._addresses.get(address)
        if state is None:
            state = _AddressState({})
        state.subscriptions[token] = callback
        # GC can remove the last listener between lookup and insertion.
        if len(state.subscriptions) == 1:
            current = self._addresses.setdefault(address, state)
            if current is not state:
                current.subscriptions[token] = callback
        self._snapshot_marker = None
        owner: LocalTopicBus | None = self

        def unsubscribe() -> None:
            nonlocal owner
            if owner is None:
                return
            # A retained cleanup handle should release the whole bus on use.
            bus, owner = owner, None
            subscribers = bus._addresses[address].subscriptions
            removed = subscribers.pop(token, None)
            if removed is not None and not subscribers:
                bus._addresses.pop(address, None)
            bus._snapshot_marker = None

        return unsubscribe

    @override
    def publish(self, *addresses: TopicName) -> None:
        with _runtime.hold():
            self._publish(addresses)

    def _publish(self, addresses: tuple[TopicName, ...]) -> None:
        deliveries = []
        for address in addresses:
            if not isinstance(address, TopicName):
                msg = "bus publication requires a TopicName"
                raise TypeError(msg)
            if (state := self._addresses.get(address)) is not None:
                deliveries.append((address, state, tuple(state.subscriptions)))
        for address in addresses:
            if (reference := self._topics.get(address)) is not None and (handle := reference()) is not None:
                handle._advance()
        if deliveries:
            self._snapshot_marker = None
        for address, state, tokens in deliveries:
            for token in tokens:
                if (callback := state.subscriptions.get(token)) is None:
                    continue
                try:
                    callback(address)
                except Exception as error:
                    state.failed += 1
                    self._report(address, callback, error)
                else:
                    state.delivered += 1

    def snapshot(self) -> TopicBusStats:
        # Allocating stats can run a finalizer that unsubscribes or publishes.
        # Retry if that changed membership or delivery counts midway through.
        while True:
            if self._snapshot_marker is None:
                self._snapshot_marker = object()
            marker = self._snapshot_marker
            topics = tuple(
                SubscriptionStats(
                    topic=address,
                    subscribers=len(state.subscriptions),
                    delivered=state.delivered,
                    failed=state.failed,
                )
                for address, state in self._addresses.copy().items()
            )
            if marker is self._snapshot_marker:
                break
        return TopicBusStats(
            topics=topics,
            delivered=sum(topic.delivered for topic in topics),
            failed=sum(topic.failed for topic in topics),
        )

    def _report(self, address: TopicName, callback: Subscriber, error: Exception) -> None:
        try:
            self._on_subscriber_error(address, callback, error)
        except Exception:
            logger.exception("topic subscriber error hook failed while reporting %r", address)


def _callback_name(callback: Subscriber) -> str:
    module = getattr(callback, "__module__", type(callback).__module__)
    qualified = getattr(callback, "__qualname__", type(callback).__qualname__)
    return f"{module}.{qualified}"


class TopicCodec(Protocol):
    """Encode the portable subset of topic addresses for an external bridge."""

    __slots__ = ()

    def encode(self, topic: TopicName) -> str | None: ...

    def decode(self, text: str) -> TopicName | None: ...


class DelimitedTopicCodec(TopicCodec):
    """Encode topics as ``kind<separator>key`` without escaping.

    The kind and key must be nonempty. The first separator must begin exactly
    after the kind. Keys may contain any further separators. Invalid inputs
    return None. An empty separator raises ValueError at construction.
    """

    def __init__(self, separator: str = ":") -> None:
        if not separator:
            message = "topic separator must not be empty"
            raise ValueError(message)
        self.separator = separator

    @override
    def encode(self, topic: TopicName) -> str | None:
        if not topic.kind or not topic.key:
            return None
        encoded = f"{topic.kind}{self.separator}{topic.key}"
        return encoded if encoded.find(self.separator) == len(topic.kind) else None

    @override
    def decode(self, text: str) -> TopicName | None:
        kind, found, key = text.partition(self.separator)
        return TopicName(kind, key) if found and kind and key else None


__all__ = [
    "CellAddress",
    "DelimitedTopicCodec",
    "DependencyAddress",
    "LocalTopicBus",
    "Subscriber",
    "SubscriberErrorHandler",
    "SubscriptionStats",
    "Topic",
    "TopicBus",
    "TopicBusStats",
    "TopicCodec",
    "TopicName",
    "watch",
]
