"""Cache reference data within one process and refresh it on demand.

A short TTL lets processes pick up tag and version changes without sharing
cache invalidation messages. The cache lives for the process, while the services
that load into it live for one invocation, so each read supplies its own loader.
"""

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from weakref import WeakValueDictionary

DEFAULT_TTL_SECONDS = 60.0


class TtlCache[KeyT, ValueT]:
    """Cache successful loads, with expiry measured from when each load finishes.

    Loads for the same key share a lock; different keys can load concurrently.
    A failed refresh propagates its error instead of serving the stale value.
    Past `max_entries`, the least recently used key is dropped. Without it nothing is evicted,
    so use a bounded key set.
    """

    def __init__(self, *, ttl_seconds: float = DEFAULT_TTL_SECONDS, max_entries: int | None = None) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._entries: OrderedDict[KeyT, tuple[float, ValueT]] = OrderedDict()
        # Active callers hold their lock strongly. The weak map lets them share it without
        # letting in-flight keys consume the bounded cache capacity.
        self._locks: WeakValueDictionary[KeyT, asyncio.Lock] = WeakValueDictionary()

    async def get(self, key: KeyT, load: Callable[[], Awaitable[ValueT]]) -> ValueT:
        """Return the cached value, calling `load` when it is missing or stale."""
        # One lock per key so a cold cache under concurrent keystrokes issues a single query
        # instead of one per in-flight autocomplete.
        cached = self._fresh(key)
        if cached is not None:
            return cached[1]
        lock = self._locks.get(key) or asyncio.Lock()
        self._locks[key] = lock
        async with lock:
            cached = self._fresh(key)
            if cached is not None:
                return cached[1]
            value = await load()
            if self._locks.get(key) is lock:
                self._entries[key] = (time.monotonic(), value)
                self._entries.move_to_end(key)
                if self._max_entries is not None and len(self._entries) > self._max_entries:
                    self._entries.popitem(last=False)
            return value

    def invalidate(self, key: KeyT | None = None) -> None:
        """Drop one cached value, or all values when `key` is `None`.

        An older load can finish for its caller without repopulating the cache.
        """
        if key is None:
            self._locks.clear()
            self._entries.clear()
        else:
            self._locks.pop(key, None)
            self._entries.pop(key, None)

    def _fresh(self, key: KeyT) -> tuple[float, ValueT] | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        stored_at, _ = entry
        if time.monotonic() - stored_at >= self._ttl_seconds:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return entry
