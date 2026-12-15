"""Position policy and asynchronous batch loading contracts."""

import asyncio
from dataclasses import dataclass
from typing import override

import anyio
import pytest

from squid_ui.sources import (
    Batch,
    BatchLoader,
    CountPrecision,
    Direction,
    ListSource,
    OffsetSource,
    Position,
    Slice,
    SourceCapabilities,
)


@dataclass(frozen=True, slots=True)
class Entry:
    key: str


class AnchoredSource:
    """Resolve stable anchors against mutable fixture keys, falling back to offsets when an anchor disappears."""

    capabilities = SourceCapabilities(backward=True, offsets=True, jumpable=True, count=CountPrecision.EXACT)

    def __init__(self, keys: tuple[str, ...]) -> None:
        self.keys = keys
        self.requests: list[Position] = []

    async def fetch(self, position: Position, fetch_size: int) -> Batch[Entry]:
        self.requests.append(position)
        if position.anchor in self.keys:
            anchor = self.keys.index(position.anchor)
            if position.direction is Direction.FORWARD:
                offset = anchor + 1
            elif position.direction is Direction.BACKWARD:
                offset = max(0, anchor - fetch_size)
            else:
                offset = anchor
        else:
            offset = min(position.offset, max(0, len(self.keys) - 1))
        items = tuple(Entry(key) for key in self.keys[offset : offset + fetch_size])
        anchor = items[0].key if items else None
        return Batch(
            Position(anchor, offset),
            items,
            previous=Position(anchor, max(0, offset - fetch_size), Direction.BACKWARD) if offset > 0 else None,
            next=Position(items[-1].key, offset + len(items), Direction.FORWARD)
            if offset + fetch_size < len(self.keys)
            else None,
            item_count=len(self.keys),
        )


async def test_loader_navigates_by_boundaries_and_accepts_resolved_positions() -> None:
    source = AnchoredSource(("a", "b", "c", "d", "e"))
    loader = BatchLoader(source, 2, lambda entry: entry.key)

    first = await loader.load()
    assert first is not None
    assert first.batch.items == (Entry("a"), Entry("b"))
    assert first.position == Position("a", 0)

    second = await loader.next(first)
    assert second is not None
    assert source.requests[-1] == Position("b", 2, Direction.FORWARD)
    assert second.batch.items == (Entry("c"), Entry("d"))
    assert second.position == Position("c", 2)

    returned = await loader.previous(second)
    assert returned is not None
    assert source.requests[-1] == Position("c", 0, Direction.BACKWARD)
    assert returned.batch.items == (Entry("a"), Entry("b"))


class RacingSource:
    """Hold each fetch behind its own event so the test controls completion order without sleeps."""

    capabilities = SourceCapabilities(backward=True)

    def __init__(self) -> None:
        self.started = {"old": asyncio.Event(), "new": asyncio.Event()}
        self.release = {"old": asyncio.Event(), "new": asyncio.Event()}

    async def fetch(self, position: Position, fetch_size: int) -> Batch[str]:
        del fetch_size
        assert position.anchor is not None
        self.started[position.anchor].set()
        await self.release[position.anchor].wait()
        return Batch(
            Position(position.anchor), (position.anchor,), previous=Position("previous"), next=Position("next")
        )


async def test_out_of_order_result_cannot_publish_state() -> None:
    source = RacingSource()
    loader = BatchLoader(source, 1, lambda item: item)
    results = {}
    finished = {"old": asyncio.Event(), "new": asyncio.Event()}

    async def fetch(name: str, position: Position) -> None:
        results[name] = await loader.load(position)
        finished[name].set()

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(fetch, "old", Position("old", 1, Direction.FORWARD))
        await source.started["old"].wait()
        tasks.start_soon(fetch, "new", Position("new", 2, Direction.FORWARD))
        await source.started["new"].wait()
        source.release["new"].set()
        await finished["new"].wait()
        source.release["old"].set()

    assert results["old"] is None
    assert results["new"] is not None and results["new"].batch.items == ("new",)


async def test_loader_rejects_results_that_contradict_capabilities() -> None:
    source = AnchoredSource(("a", "b"))
    source.capabilities = SourceCapabilities()
    with pytest.raises(ValueError, match="uncountable source returned a total"):
        await BatchLoader(source, 2, lambda entry: entry.key).load()

    class InvalidExactSource:
        capabilities = SourceCapabilities(offsets=True, count=CountPrecision.EXACT)

        async def fetch(self, position: Position, fetch_size: int) -> Batch[Entry]:
            del position, fetch_size
            return Batch(Position(offset=1), (Entry("a"),), item_count=1)

    with pytest.raises(ValueError, match="beyond its total"):
        await BatchLoader(InvalidExactSource(), 2, lambda entry: entry.key).load(Position(offset=1))


async def test_fixed_source_groups_are_aligned_and_counted_without_claiming_fit() -> None:
    source = ListSource(tuple(str(i) for i in range(23)), fixed_groups=True)
    loader = BatchLoader(source, 10, str)
    loaded = await loader.load(Position(offset=21))
    assert loaded is not None
    assert loaded.position.offset == 20
    assert loaded.batch.items == ("20", "21", "22")
    assert source.capabilities.group_count(loaded.batch, 10) == 3
    previous = await loader.previous(loaded)
    assert previous is not None and previous.position.offset == 10
    assert source.capabilities.group_count(previous.batch, 10) == 3
    ordinary = ListSource(tuple(str(i) for i in range(23)))
    assert ordinary.capabilities.group_count(loaded.batch, 10) is None


@pytest.mark.parametrize(("offset", "expected"), [(-1, 0), (1, 0), (3, 2), (10, 4)])
async def test_offset_source_resolves_the_group_containing_the_requested_item(offset: int, expected: int) -> None:
    items = ("a", "b", "c", "d", "e")

    class Entries(OffsetSource[str]):
        @override
        async def read(self, offset: int, limit: int) -> Slice[str]:
            return Slice(items[offset : offset + limit], len(items))

    loaded = await BatchLoader(Entries(), 2, str).load(Position(offset=offset))
    assert loaded is not None
    assert loaded.position == Position(offset=expected)
    assert loaded.batch.items == items[expected : expected + 2]
