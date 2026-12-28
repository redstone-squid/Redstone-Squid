import asyncio
from collections.abc import Coroutine
from typing import Any

from pydantic import TypeAdapter

from squid.core.answer_cache import AnswerCache, AnswerSharing


class MemoryStore:
    def __init__(self) -> None:
        self.values: dict[str, bytes] = {}

    async def get(self, key: str) -> bytes | None:
        return self.values.get(key)

    async def set(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        self.values[key] = value

    async def claim(self, key: str, *, ttl_seconds: int) -> bool:
        return self.values.setdefault(key, b"") == b""

    async def release(self, key: str) -> None:
        self.values.pop(key, None)


async def test_processes_share_answers_and_serve_outdated_ones_while_refreshing() -> None:
    store = MemoryStore()
    jobs: list[Coroutine[Any, Any, None]] = []
    caches = []
    for _ in range(2):
        sharing = AnswerSharing()
        sharing.connect(store, jobs.append)
        caches.append(AnswerCache("numbers", TypeAdapter(tuple[int, ...]), sharing))
    first, second = caches
    loads = 0

    async def load() -> tuple[int, ...]:
        nonlocal loads
        loads += 1
        return (loads,)

    # Concurrent callers wait for one load, which the other process then reads.
    assert await asyncio.gather(first.get("a", load), first.get("a", load)) == [(1,), (1,)]
    assert await second.get("a", load) == (1,)
    assert jobs == []

    # A new revision outdates the answer: both processes still return it, and refresh it once.
    assert await first.get("a", load, revision="2") == (1,)
    assert await first.get("a", load, revision="2") == (1,)
    assert len(jobs) == 1
    await jobs.pop()
    assert await second.get("a", load, revision="2") == (2,)
    assert jobs == []
    assert loads == 2
