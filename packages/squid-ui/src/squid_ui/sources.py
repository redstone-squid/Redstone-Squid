"""Fetch ordered content a batch at a time for paginated interfaces.

A BatchSource fetches items at a Position and returns a Batch with the position it
actually resolved. Positions can carry a stable item key, a numeric offset, or both;
the source decides which it can use. BatchLoader turns next, previous, and refresh
requests into fetches and discards results overtaken by a newer request.
"""

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Protocol, override, runtime_checkable

from squid_ui.chrome import Chrome
from squid_ui.content.text import TextLike


def _check_fetch_size(size: int) -> None:
    if type(size) is not int or size < 1:
        message = "fetch_size must be a positive integer"
        raise ValueError(message)


class Direction(StrEnum):
    """How a source interprets a position's anchor."""

    AROUND = "around"
    FORWARD = "forward"
    BACKWARD = "backward"


@dataclass(frozen=True, slots=True)
class Position:
    """An optional stable item anchor plus a zero-based offset and navigation direction.

    The source defines how anchor and offset interact. Resolved batches use AROUND;
    FORWARD and BACKWARD describe requests beyond an anchor.
    """

    anchor: str | None = None
    offset: int = 0
    direction: Direction = Direction.AROUND

    def __post_init__(self) -> None:
        if type(self.offset) is not int:
            message = "Position.offset must be an integer"
            raise ValueError(message)


ORIGIN = Position()


class Chronology(StrEnum):
    """Which end of time a list starts from.

    Widgets use it to label paging by time. Declare it only for lists sorted by time: the
    labels then name where each step leads, such as "Older" for the next page of a list that
    starts with the newest items. Without it, widgets say "Previous" and "Next".
    """

    NEWEST_FIRST = "newest_first"
    OLDEST_FIRST = "oldest_first"

    def step_labels(self, chrome: Chrome) -> tuple[TextLike, TextLike]:
        """The labels for moving toward the start and toward the end of the list."""
        if self is Chronology.NEWEST_FIRST:
            return chrome.newer, chrome.older
        return chrome.older, chrome.newer


class CountPrecision(StrEnum):
    """Accuracy of the total a source returns with each batch."""

    NONE = "none"
    APPROXIMATE = "approximate"
    EXACT = "exact"


@dataclass(frozen=True, slots=True)
class SourceCapabilities:
    """Navigation, count precision, and optional fixed grouping promises.

    fixed_groups promises complete, fetch_size-aligned groups and consecutive neighbour
    addresses. prefetch allows the host to fetch a batch during
    delivery. That fetch must be read-only and safe to cancel and retry.
    """

    backward: bool = False
    offsets: bool = False
    jumpable: bool = False
    count: CountPrecision = CountPrecision.NONE
    fixed_groups: bool = False
    prefetch: bool = False
    optional_count: bool = False
    """Allow a batch to omit its total when counting would exceed the query budget."""

    def group_count[T](self, batch: Batch[T], fetch_size: int) -> int | None:
        """Count declared groups, independently of target fit certification."""
        _check_fetch_size(fetch_size)
        if self.fixed_groups and self.count is CountPrecision.EXACT and batch.item_count is not None:
            return (batch.item_count + fetch_size - 1) // fetch_size
        return None

    def __post_init__(self) -> None:
        if self.fixed_groups and not self.offsets:
            message = "fixed item groups require offset addresses"
            raise ValueError(message)
        if self.jumpable and not self.offsets:
            message = "a jumpable source must know offsets"
            raise ValueError(message)
        if self.count is not CountPrecision.NONE and not self.offsets:
            message = "a countable source must know offsets"
            raise ValueError(message)

    def validate[T](self, batch: Batch[T], fetch_size: int) -> None:
        """Check the fetched window against the source's declared navigation and count guarantees."""
        _check_fetch_size(fetch_size)
        if len(batch.items) > fetch_size:
            message = f"BatchSource returned {len(batch.items)} items for fetch_size {fetch_size}"
            raise ValueError(message)
        if self.fixed_groups:
            if batch.position.offset % fetch_size:
                message = "a fixed-group source returned an unaligned position"
                raise ValueError(message)
            if batch.has_next and len(batch.items) != fetch_size:
                message = "a fixed-group source returned an incomplete nonfinal group"
                raise ValueError(message)
            if batch.next is not None and batch.next.offset != batch.position.offset + fetch_size:
                message = "a fixed-group source returned a nonconsecutive next group"
                raise ValueError(message)
            if self.backward and batch.has_previous != (batch.position.offset > 0):
                message = "a fixed-group source returned a previous link inconsistent with its position"
                raise ValueError(message)
            if batch.previous is not None and batch.previous.offset != batch.position.offset - fetch_size:
                message = "a fixed-group source returned a nonconsecutive previous group"
                raise ValueError(message)
            if self.count is CountPrecision.EXACT and batch.item_count is not None:
                if batch.position.offset > max(0, (batch.item_count - 1) // fetch_size * fetch_size):
                    message = "an exact source returned a position beyond its final fixed-group"
                    raise ValueError(message)
                expected = min(fetch_size, max(0, batch.item_count - batch.position.offset))
                if len(batch.items) != expected or batch.has_next != (
                    batch.position.offset + expected < batch.item_count
                ):
                    message = "a fixed-group source returned content inconsistent with its exact count"
                    raise ValueError(message)
        if not self.backward and batch.has_previous:
            message = "a forward-only source returned has_previous=True"
            raise ValueError(message)
        if self.count is CountPrecision.NONE and batch.item_count is not None:
            message = "an uncountable source returned a total"
            raise ValueError(message)
        if self.count is not CountPrecision.NONE and not self.optional_count and batch.item_count is None:
            message = "a countable source omitted its total"
            raise ValueError(message)
        if (
            self.count is CountPrecision.EXACT
            and batch.item_count is not None
            and batch.position.offset + len(batch.items) > batch.item_count
        ):
            message = "an exact source returned a batch beyond its total"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class Batch[ItemT]:
    """One fetched slice and the source's addresses for its neighbours.

    The loader follows `previous` and `next` verbatim. An address may use an
    offset or a source-defined anchor; the source owns their interpretation.
    None means the source has reached that end of the collection.
    """

    position: Position
    items: tuple[ItemT, ...]
    previous: Position | None = None
    next: Position | None = None
    item_count: int | None = None

    @property
    def has_previous(self) -> bool:
        return self.previous is not None

    @property
    def has_next(self) -> bool:
        return self.next is not None

    def __post_init__(self) -> None:
        if self.position.direction is not Direction.AROUND:
            message = "a resolved Batch.position must use Direction.AROUND"
            raise ValueError(message)
        if self.position.offset < 0:
            message = "a resolved Batch.position cannot have a negative offset"
            raise ValueError(message)
        if self.item_count is not None and (type(self.item_count) is not int or self.item_count < 0):
            message = "Batch.item_count must be a non-negative integer"
            raise ValueError(message)


class BatchSource[ItemT](Protocol):
    """An async ordered source with one validated capability declaration."""

    @property
    def capabilities(self) -> SourceCapabilities: ...

    async def fetch(self, position: Position, fetch_size: int, /) -> Batch[ItemT]:
        """Fetch at most ``fetch_size`` items around or beyond ``position``."""
        ...


@runtime_checkable
class Locatable[ItemT](Protocol):
    """Resolve a key without reading every page of a remote collection."""

    async def locate(self, key: str, identity: Callable[[ItemT], str], size: int, /) -> Position | None: ...


@dataclass(frozen=True, slots=True)
class Slice[ItemT]:
    items: tuple[ItemT, ...]
    total: int


@dataclass(frozen=True, slots=True)
class Window[ItemT]:
    """Rows and opaque addresses of the neighboring windows."""

    items: tuple[ItemT, ...]
    previous: str | None = None
    next: str | None = None


class CursorSource[ItemT](ABC):
    """Follow opaque tokens without counting the collection."""

    capabilities = SourceCapabilities(backward=True)

    @abstractmethod
    async def read(self, cursor: str | None, limit: int, /) -> Window[ItemT]: ...

    async def fetch(self, position: Position, fetch_size: int) -> Batch[ItemT]:
        _check_fetch_size(fetch_size)
        window = await self.read(position.anchor, fetch_size)
        return Batch(
            Position(position.anchor),
            window.items,
            previous=Position(window.previous) if window.previous is not None else None,
            next=Position(window.next) if window.next is not None else None,
        )


class OffsetSource[ItemT](ABC):
    """Implement read() to return complete slices with an exact count."""

    capabilities = SourceCapabilities(
        backward=True, offsets=True, fixed_groups=True, jumpable=True, count=CountPrecision.EXACT, prefetch=True
    )

    @abstractmethod
    async def read(self, offset: int, limit: int, /) -> Slice[ItemT]: ...

    async def fetch(self, position: Position, fetch_size: int) -> Batch[ItemT]:
        _check_fetch_size(fetch_size)
        offset = max(0, position.offset) // fetch_size * fetch_size
        # A collection may shrink again between the count and the retry.
        # Fall back to the first group if its tail keeps disappearing.
        for _ in range(3):
            result = await self.read(offset, fetch_size)
            if result.total <= 0:
                offset = 0
                break
            if offset < result.total:
                break
            offset = (result.total - 1) // fetch_size * fetch_size
        else:
            offset = 0
            result = await self.read(0, fetch_size)
        return Batch(
            Position(offset=offset),
            result.items,
            previous=Position(offset=offset - fetch_size) if offset else None,
            next=Position(offset=offset + fetch_size) if offset + fetch_size < result.total else None,
            item_count=result.total,
        )


class ListSource[ItemT](BatchSource[ItemT]):
    """Snapshot an iterable without copying its items.

    Windows ignore anchors and direction and clamp offsets to existing items.
    Set fixed_groups to align windows to complete groups of fetch_size items."""

    def __init__(self, items: Iterable[ItemT], *, fixed_groups: bool = False) -> None:
        self.items = tuple(items)
        self._capabilities = SourceCapabilities(
            backward=True, offsets=True, jumpable=True, count=CountPrecision.EXACT, fixed_groups=fixed_groups
        )

    @property
    @override
    def capabilities(self) -> SourceCapabilities:
        return self._capabilities

    async def locate(self, key: str, identity: Callable[[ItemT], str], size: int) -> Position | None:
        _check_fetch_size(size)
        for index, item in enumerate(self.items):
            if identity(item) == key:
                return Position(offset=index // size * size)
        return None

    @override
    async def fetch(self, position: Position, fetch_size: int) -> Batch[ItemT]:
        return self.window(position, fetch_size)

    def window(self, position: Position, fetch_size: int, *, numbered: bool = False) -> Batch[ItemT]:
        """Clamp to an existing item, aligning numbered pages to the group containing it."""
        _check_fetch_size(fetch_size)
        offset = min(max(0, position.offset), max(0, len(self.items) - 1))
        if numbered or self.capabilities.fixed_groups:
            offset = offset // fetch_size * fetch_size
        visible = self.items[offset : offset + fetch_size]
        return Batch(
            Position(offset=offset),
            visible,
            previous=Position(offset=max(0, offset - fetch_size)) if offset > 0 else None,
            next=Position(offset=offset + len(visible)) if offset + len(visible) < len(self.items) else None,
            item_count=len(self.items),
        )


@dataclass(frozen=True, slots=True)
class LoadedBatch[ItemT]:
    """One fetched batch and the stable keys used to render and navigate its rows."""

    batch: Batch[ItemT]
    keys: tuple[str, ...]

    @classmethod
    def from_batch(cls, batch: Batch[ItemT], identity: Callable[[ItemT], str]) -> LoadedBatch[ItemT]:
        keys = tuple(map(identity, batch.items))
        if not all(isinstance(key, str) and key for key in keys) or len(set(keys)) != len(keys):
            message = "source item identities must be nonempty strings and unique within a batch"
            raise ValueError(message)
        return cls(batch, keys)

    @property
    def position(self) -> Position:
        return self.batch.position


class BatchLoader[ItemT]:
    """Load batches and ignore results superseded by a newer request on this loader.

    Starting another request does not cancel an earlier fetch. A stale successful result
    returns None before validation; fetch exceptions still propagate. Item identities
    must be stable, unique, nonempty strings.

    Use numbered=True to require complete groups from a jumpable window source.
    Reload the group containing the resolved item, or the last group when
    an exact window source resolves the request just past its final item.
    """

    def __init__(
        self,
        source: BatchSource[ItemT],
        fetch_size: int,
        identity: Callable[[ItemT], str],
        *,
        initial: Position = ORIGIN,
        numbered: bool = False,
    ) -> None:
        _check_fetch_size(fetch_size)
        if numbered and not source.capabilities.jumpable:
            message = "numbered pagination requires arbitrary offset access"
            raise ValueError(message)
        self.source = source
        self.fetch_size = fetch_size
        self.identity = identity
        self.initial = initial
        self.numbered = numbered
        self._request_token = 0

    async def load(
        self,
        position: Position | None = None,
        *,
        previous: LoadedBatch[ItemT] | None = None,
    ) -> LoadedBatch[ItemT] | None:
        """Load an explicit position or refresh the previous batch, returning None if superseded.

        Validate the latest result against the requested fetch_size and source capabilities.
        The source's resolved position is authoritative, including when its anchor moved.
        """
        requested = position if position is not None else previous.position if previous is not None else self.initial
        capabilities = self.source.capabilities
        align = self.numbered and not capabilities.fixed_groups
        if align and requested.anchor is None and requested.direction is Direction.AROUND:
            # Seek directly to the containing page. Only the source can resolve anchors.
            requested = Position(offset=max(0, requested.offset) // self.fetch_size * self.fetch_size)
        self._request_token += 1
        token = self._request_token
        fetched = await self.source.fetch(requested, self.fetch_size)
        if token != self._request_token:
            return None
        if align:
            for retry in range(3):
                total = fetched.item_count if capabilities.count is CountPrecision.EXACT else None
                # Retry an aligned request only when its page disappeared.
                if retry and (total is None or requested.offset < total):
                    break
                offset = fetched.position.offset
                if offset and offset == total:
                    offset -= 1
                aligned = offset // self.fetch_size * self.fetch_size
                if aligned == fetched.position.offset:
                    break
                capabilities.validate(fetched, self.fetch_size)
                # As in OffsetSource, fall back to the first group under sustained shrinkage.
                requested = Position(offset=aligned if retry < 2 else 0)
                fetched = await self.source.fetch(requested, self.fetch_size)
                if token != self._request_token:
                    return None
            capabilities = replace(capabilities, fixed_groups=True)
        capabilities.validate(fetched, self.fetch_size)
        return LoadedBatch.from_batch(fetched, self.identity)

    async def next(self, current: LoadedBatch[ItemT]) -> LoadedBatch[ItemT] | None:
        """Load the batch after the visible trailing identity."""
        batch = current.batch
        if not batch.has_next:
            return None
        return await self.load(batch.next, previous=current)

    async def previous(self, current: LoadedBatch[ItemT]) -> LoadedBatch[ItemT] | None:
        """Load the batch before the visible leading identity."""
        batch = current.batch
        if not self.source.capabilities.backward or not batch.has_previous:
            return None
        return await self.load(batch.previous, previous=current)


def batch_footer[ItemT](
    chrome: Chrome, capabilities: SourceCapabilities, loaded: LoadedBatch[ItemT], fetch_size: int
) -> TextLike | None:
    """Describe only the numeric position the source's capabilities support."""
    batch = loaded.batch
    if not batch.items or not capabilities.offsets:
        return None
    first = batch.position.offset + 1
    last = batch.position.offset + len(batch.items)
    if (pages := capabilities.group_count(batch, fetch_size)) is not None and capabilities.jumpable:
        # One authored group needs no group-number footer; target fit is separate.
        return chrome.page_footer(batch.position.offset // fetch_size + 1, pages) if pages > 1 else None
    if capabilities.count is CountPrecision.EXACT and batch.item_count is not None:
        return chrome.total_range_footer(first, last, batch.item_count)
    if capabilities.count is CountPrecision.APPROXIMATE and batch.item_count is not None:
        return chrome.approximate_total_footer(first, last, batch.item_count)
    return chrome.range_footer(first, last)


__all__ = [
    "ORIGIN",
    "Batch",
    "BatchLoader",
    "BatchSource",
    "Chronology",
    "CountPrecision",
    "CursorSource",
    "Direction",
    "ListSource",
    "LoadedBatch",
    "Locatable",
    "OffsetSource",
    "Position",
    "Slice",
    "SourceCapabilities",
    "Window",
]
