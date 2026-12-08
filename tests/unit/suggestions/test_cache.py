"""Expiring suggestion cache tests."""

from functools import partial

import anyio

from squid.core.cache import TtlCache


class CountingLoader:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def load(self, key: str) -> str:
        self.calls.append(key)
        # Let concurrent callers reach the same miss before this load finishes.
        await anyio.sleep(0)
        return f"{key}-{len(self.calls)}"


async def test_a_hit_within_the_ttl_does_not_reload() -> None:
    loader = CountingLoader()
    cache = TtlCache[str, str](ttl_seconds=60)
    assert await cache.get("a", partial(loader.load, "a")) == "a-1"
    assert await cache.get("a", partial(loader.load, "a")) == "a-1"
    assert loader.calls == ["a"]


async def test_an_expired_entry_reloads() -> None:
    loader = CountingLoader()
    cache = TtlCache[str, str](ttl_seconds=0)
    assert await cache.get("a", partial(loader.load, "a")) == "a-1"
    assert await cache.get("a", partial(loader.load, "a")) == "a-2"


async def test_invalidate_drops_one_key_or_everything() -> None:
    loader = CountingLoader()
    cache = TtlCache[str, str](ttl_seconds=60)
    await cache.get("a", partial(loader.load, "a"))
    await cache.get("b", partial(loader.load, "b"))
    cache.invalidate("a")
    await cache.get("a", partial(loader.load, "a"))
    await cache.get("b", partial(loader.load, "b"))
    assert loader.calls == ["a", "b", "a"]
    cache.invalidate()
    await cache.get("b", partial(loader.load, "b"))
    assert loader.calls == ["a", "b", "a", "b"]


async def test_concurrent_misses_on_one_key_issue_a_single_load() -> None:
    loader = CountingLoader()
    cache = TtlCache[str, str](ttl_seconds=60)
    results: list[str] = []

    async def fetch() -> None:
        results.append(await cache.get("a", partial(loader.load, "a")))

    async with anyio.create_task_group() as tasks:
        for _ in range(10):
            tasks.start_soon(fetch)

    assert loader.calls == ["a"]
    assert results == ["a-1"] * 10


async def test_invalidation_during_load_keeps_the_new_value() -> None:
    cache = TtlCache[str, str]()
    started, release = anyio.Event(), anyio.Event()

    async def old() -> str:
        started.set()
        await release.wait()
        return "old"

    async def new() -> str:
        return "new"

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(cache.get, "a", old)
        await started.wait()
        cache.invalidate("a")
        assert await cache.get("a", new) == "new"
        release.set()
    assert await cache.get("a", old) == "new"
