"""Cache slow answers that may trail the database, shared between processes when connected."""

import asyncio
import hashlib
import json
import time
import zlib
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Coroutine, Hashable
from dataclasses import dataclass
from functools import cached_property
from typing import Any, Protocol
from weakref import WeakValueDictionary

from pydantic import TypeAdapter

_CLAIM_SECONDS = 30


class AnswerStore(Protocol):
    """Storage every process reads. An unavailable store finds nothing and grants every claim."""

    async def get(self, key: str) -> bytes | None: ...

    async def set(self, key: str, value: bytes, *, ttl_seconds: int, claim: str | None = None) -> bool:
        """Publish and consume the refresh claim, returning False if ownership was lost."""
        ...

    async def claim(self, key: str, *, ttl_seconds: int) -> str | None:
        """Reserve a refresh and return its token, or None if another process owns it."""
        ...


class AnswerSharing:
    """What a process's `AnswerCache`s share answers through, and where they refresh them.

    Until a process connects it, its caches keep their own answers and callers wait for refreshes.
    """

    def __init__(self) -> None:
        self.store: AnswerStore | None = None
        self.start: Callable[[Coroutine[Any, Any, None]], object] | None = None

    def connect(self, store: AnswerStore | None, start: Callable[[Coroutine[Any, Any, None]], object]) -> None:
        """Share answers through `store`, if any, and refresh them in jobs run by `start`."""
        self.store = store
        self.start = start


@dataclass(frozen=True, slots=True)
class _Answer[ValueT]:
    value: ValueT
    revision: str
    loaded_at: float

    def is_current(self, revision: str, ttl_seconds: float) -> bool:
        return self.revision == revision and self.age < ttl_seconds

    @property
    def age(self) -> float:
        # Wall time, since other processes read it.
        return time.time() - self.loaded_at


class AnswerCache[ValueT]:
    """Cache answers by request, returning an outdated one while a new one loads.

    An answer is outdated after `ttl_seconds`, or once the caller's `revision` differs from the
    one it was loaded at. It is still returned until `keep_seconds`, and one process refreshes it
    meanwhile. So callers wait only for answers nobody asked for recently.

    Keys must have the same `repr` in every process, which rules out sets.
    """

    def __init__(
        self,
        name: str,
        answers: TypeAdapter[ValueT],
        sharing: AnswerSharing,
        *,
        ttl_seconds: float = 300.0,
        keep_seconds: int = 3 * 3600,
        max_entries: int = 512,
    ) -> None:
        self._name = name
        self._adapter = answers
        self._sharing = sharing
        self._ttl_seconds = ttl_seconds
        self._keep_seconds = keep_seconds
        self._max_entries = max_entries
        self._entries: OrderedDict[Hashable, _Answer[ValueT]] = OrderedDict()
        self._locks: WeakValueDictionary[Hashable, asyncio.Lock] = WeakValueDictionary()
        self._refreshing: set[Hashable] = set()

    async def get(self, key: Hashable, load: Callable[[], Awaitable[ValueT]], *, revision: str = "") -> ValueT:
        """Return the answer for `key`. `load` may run after the caller has finished."""
        answer = self._available(key, revision)
        if answer is not None:
            return answer.value
        # Coalesce the shared lookup as well as the database load. A delayed
        # store read must not overwrite an answer another caller just loaded.
        async with self._locks.setdefault(key, asyncio.Lock()):
            answer = self._available(key, revision)
            if answer is not None:
                return answer.value
            answer = await self._find(key)
            if answer is not None:
                if answer.is_current(revision, self._ttl_seconds):
                    return answer.value
                if self._sharing.start is not None:
                    self._refresh_later(key, load, revision)
                    return answer.value
            return (await self._load(key, load, revision)).value

    def _available(self, key: Hashable, revision: str) -> _Answer[ValueT] | None:
        """Serve a local hit or a retained answer while its refresh runs."""
        answer = self._entries.get(key)
        if answer is not None and (
            answer.is_current(revision, self._ttl_seconds)
            or (key in self._refreshing and answer.age < self._keep_seconds)
        ):
            self._entries.move_to_end(key)
            return answer
        return None

    async def _find(self, key: Hashable) -> _Answer[ValueT] | None:
        """The newest answer this process or the store has, even if outdated."""
        answer = self._entries.get(key)
        if self._sharing.store is not None and (packed := await self._sharing.store.get(self._stored_key(key))):
            shared = self._unpack(packed)
            if shared is not None and (answer is None or shared.loaded_at > answer.loaded_at):
                self._remember(key, shared)
                answer = shared
        return answer if answer is not None and answer.age < self._keep_seconds else None

    async def _load(
        self, key: Hashable, load: Callable[[], Awaitable[ValueT]], revision: str, *, claim: str | None = None
    ) -> _Answer[ValueT]:
        answer = _Answer(await load(), revision, time.time())
        store = self._sharing.store
        if store is None or await store.set(
            self._stored_key(key), self._pack(answer), ttl_seconds=self._keep_seconds, claim=claim
        ):
            self._remember(key, answer)
        return answer

    def _refresh_later(self, key: Hashable, load: Callable[[], Awaitable[ValueT]], revision: str) -> None:
        if key in self._refreshing or self._sharing.start is None:
            return
        self._refreshing.add(key)
        try:
            self._sharing.start(self._refresh(key, load, revision))
        except RuntimeError:
            # The process is shutting down and takes no more jobs.
            self._refreshing.discard(key)

    async def _refresh(self, key: Hashable, load: Callable[[], Awaitable[ValueT]], revision: str) -> None:
        try:
            async with self._locks.setdefault(key, asyncio.Lock()):
                # A reader past the retention limit may have reloaded while this job waited.
                answer = self._entries.get(key)
                if answer is not None and answer.is_current(revision, self._ttl_seconds):
                    return
                store = self._sharing.store
                claim = None
                if store is not None:
                    claim = await store.claim(self._stored_key(key), ttl_seconds=_CLAIM_SECONDS)
                    if claim is None:
                        return
                # A failed load keeps its claim, which spaces out the retries.
                await self._load(key, load, revision, claim=claim)
        finally:
            self._refreshing.discard(key)

    def _remember(self, key: Hashable, answer: _Answer[ValueT]) -> None:
        self._entries[key] = answer
        self._entries.move_to_end(key)
        if len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    @cached_property
    def _prefix(self) -> str:
        # Releases that disagree on an answer's shape run side by side during a deploy.
        shape = hashlib.sha256(json.dumps(self._adapter.json_schema(), sort_keys=True).encode()).hexdigest()
        return f"squid-answers:{self._name}:{shape[:12]}"

    def _stored_key(self, key: Hashable) -> str:
        return f"{self._prefix}:{hashlib.sha256(repr(key).encode()).hexdigest()}"

    def _pack(self, answer: _Answer[ValueT]) -> bytes:
        head = f"{answer.loaded_at}\n{answer.revision}\n".encode()
        return zlib.compress(head + self._adapter.dump_json(answer.value))

    def _unpack(self, packed: bytes) -> _Answer[ValueT] | None:
        try:
            loaded_at, revision, value = zlib.decompress(packed).split(b"\n", 2)
            return _Answer(self._adapter.validate_json(value), revision.decode(), float(loaded_at))
        except ValueError, zlib.error:  # pydantic's ValidationError is a ValueError
            return None
