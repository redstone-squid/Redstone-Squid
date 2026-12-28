from collections.abc import Coroutine
from typing import Any

import anyio
from pydantic import TypeAdapter

from squid.core.answer_cache import AnswerCache, AnswerSharing


class MemoryStore:
    def __init__(self) -> None:
        self.values: dict[str, bytes] = {}
        self.claims: set[str] = set()

    async def get(self, key: str) -> bytes | None:
        return self.values.get(key)

    async def set(self, key: str, value: bytes, *, ttl_seconds: int, claim: str | None = None) -> bool:
        if claim is not None:
            self.claims.remove(key)
        self.values[key] = value
        return True

    async def claim(self, key: str, *, ttl_seconds: int) -> str | None:
        if key in self.claims:
            return None
        self.claims.add(key)
        return "token"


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
        await anyio.sleep(0)
        loads += 1
        return (loads,)

    # Concurrent callers wait for one load, which the other process then reads.
    async def read() -> None:
        assert await first.get("a", load) == (1,)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(read)
        tasks.start_soon(read)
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
