"""Own a collection's loaded batch and focused item as one browsing session.

Commands are relative to a displayed revision. Fetches produce candidates and
publish them in a fresh action only if that revision is still current. Components
observe `operation.status` to let their host schedule work and show progress.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

import squid_ui as ui
from squid_reactivity import Reactive, computed, state, transaction
from squid_reactivity.operations import OperationDefinition, OperationExecution, Pending, PreparedRead, ProgressReporter
from squid_ui import nav, pages
from squid_ui.layout import navigation_sequence
from squid_ui.planning.pagination.cursors import recover_anchor
from squid_ui.sources import (
    ORIGIN,
    Batch,
    BatchLoader,
    BatchSource,
    Chronology,
    CountPrecision,
    ListSource,
    LoadedBatch,
    Locatable,
    Position,
    SourceCapabilities,
)
from squid_ui_widgets._content import require_key
from squid_ui_widgets._source_page import BrowseControls

type LiveRows[ItemT] = Callable[[], Sequence[ItemT]]
"""Reads a complete collection from reactive state, in display order."""

type _Movement = Literal["refresh", "previous", "next", "seek", "reveal"]


@dataclass(frozen=True, slots=True)
class BrowseSnapshot[ItemT]:
    """One accepted batch, with an optional focused item."""

    loaded: LoadedBatch[ItemT]
    focus: str | None = None
    anchor: str | None = None
    part: int = 0
    notice: Literal["removed", "end"] | None = None
    sequence: int = field(default_factory=navigation_sequence.__next__)
    focus_index: int | None = field(init=False, repr=False)

    def __post_init__(self) -> None:
        index = self.loaded.keys.index(self.focus) if self.focus is not None else None
        object.__setattr__(self, "focus_index", index)

    def follow(self, source: ListSource[ItemT], loader: BatchLoader[ItemT]) -> BrowseSnapshot[ItemT]:
        """Show the same place in newer rows, reopening the focused item while it exists."""
        position, target = self.loaded.position, self.focus or self.anchor
        if target is not None:
            index = next((i for i, item in enumerate(source.items) if loader.identity(item) == target), None)
            if index is not None:
                position = Position(offset=index)
        batch = source.window(position, loader.fetch_size, numbered=loader.numbered)
        loaded = LoadedBatch.from_batch(batch, loader.identity)
        removed = self.focus is not None and self.focus not in loaded.keys
        if target is not None and target not in loaded.keys:
            target = recover_anchor(target, self.loaded.keys, set(loaded.keys))
        return replace(
            self,
            loaded=loaded,
            focus=None if removed else self.focus,
            anchor=target,
            notice="removed" if removed else self.notice,
        )


class BrowseSession[ItemT](Reactive):
    """Reusable browsing state, independent of detail rendering and frontend events.

    A source instance identifies one collection, including its filters and ordering.
    Replace it with `reset` when those change. Use `controls` to bind event handlers
    to the displayed revision. Direct commands act on the current collection.

    Pass a function to show rows held in reactive state. The session then follows
    them without loading, and there is nothing to `refresh`. An open item closes when
    its row disappears and reopens if the row returns before the reader moves on.
    """

    displayed: pages.ReadingPosition = state(opaque=True)
    _accepted: tuple[BrowseSnapshot[ItemT], BatchSource[ItemT]] | None = state(None, opaque=True)
    _page_size: int = state()
    revision: int = state(0)
    visit: int = state(0)
    operation: OperationExecution[None, None] | None = state(None, opaque=True)
    _request: _Request[ItemT] | None = state(None, opaque=True)
    _source: BatchSource[ItemT] | LiveRows[ItemT] = state(opaque=True)

    def __init__(
        self,
        source: BatchSource[ItemT] | LiveRows[ItemT],
        *,
        identity: Callable[[ItemT], str],
        pagination: pages.Pagination | None = None,
        initial: Batch[ItemT] | None = None,
        initial_position: Position | None = None,
    ) -> None:
        if initial is not None and initial_position is not None:
            message = "initial already supplies a position, omit initial_position"
            raise ValueError(message)
        self.pagination = pagination or pages.auto()
        self.displayed = pages.ReadingPosition()
        # Live rows may not be readable until the owner has loaded them.
        self._validate_source(ListSource[ItemT]((), fixed_groups=True) if callable(source) else source)
        self._source = source
        self.identity = identity
        self._page_size = self.pagination.size
        if callable(source):
            if initial is not None or initial_position is not None:
                message = "live rows start at their first page"
                raise ValueError(message)
        elif initial is None:
            self._start(_Request(None, "refresh", initial_position))
        else:
            self.replace(initial)

    def controls(self, *, key: str, chronology: Chronology | None = None) -> BrowseControls[ItemT]:
        """Bind actions and pagination to this render's revision and host labels."""
        return BrowseControls(
            session=self,
            key=require_key(key, name="BrowseControls.key"),
            chrome=ui.use(ui.chrome.current, default=ui.chrome.default),
            revision=self.revision,
            snapshot=self.snapshot,
            focused_item=self.focused_item,
            capabilities=self.capabilities,
            page_size=self.page_size,
            displayed=self.displayed,
            can_step_back=self.can_step(-1),
            can_step_forward=self.can_step(1),
            _operation=self.operation,
            _status=self.operation.status if self.operation is not None else None,
            _factory=self.pagination.controls or ui.use(nav.factory, default=nav.auto),
            _chronology=chronology,
        )

    @computed
    def source(self) -> BatchSource[ItemT]:
        """The collection being browsed, with the latest rows when they are live."""
        source = self._source
        return ListSource(source(), fixed_groups=True) if callable(source) else source

    @computed
    def snapshot(self) -> BrowseSnapshot[ItemT] | None:
        """The displayed batch, or `None` until the first successful load."""
        accepted = self._accepted
        if not callable(self._source):
            return None if accepted is None else accepted[0]
        source = self.source
        assert isinstance(source, ListSource)
        if accepted is None:
            batch = source.window(ORIGIN, self.page_size, numbered=self.numbered)
            return BrowseSnapshot(LoadedBatch.from_batch(batch, self.identity), sequence=0)
        snapshot, seen = accepted
        return snapshot if seen is source else snapshot.follow(source, self._loader())

    @property
    def items(self) -> tuple[ItemT, ...]:
        """Items on the displayed page, empty until the first successful load."""
        snapshot = self.snapshot
        return snapshot.loaded.batch.items if snapshot is not None else ()

    @computed
    def focus(self) -> str | None:
        return None if self.snapshot is None else self.snapshot.focus

    @property
    def focused_item(self) -> ItemT | None:
        current = self.snapshot
        if current is None or current.focus_index is None:
            return None
        return current.loaded.batch.items[current.focus_index]

    @property
    def busy(self) -> bool:
        return self.operation is not None and isinstance(self.operation.status, Pending)

    def replace(self, batch: Batch[ItemT]) -> None:
        """Seed an already fetched overview and supersede any in-flight request."""
        # A window presentation still has to honor the source's grouping guarantees.
        capabilities = self.capabilities if self.numbered else self.source.capabilities
        capabilities.validate(batch, self.page_size)
        self._publish(BrowseSnapshot(LoadedBatch.from_batch(batch, self.identity)))

    def reset(self, source: BatchSource[ItemT]) -> None:
        """Start a different collection without retaining its predecessor's focus."""
        self._validate_source(source)
        with transaction():
            self._source = source
            self.visit += 1
            self._accepted = None
            self._request = None
            self.revision += 1
            self._start(_Request(None, "refresh"))

    def update(self, source: BatchSource[ItemT]) -> None:
        """Show a newer version of the same collection, keeping the open item while it exists."""
        self._validate_source(source)
        self._source = source
        self.refresh()

    def _validate_source(self, source: BatchSource[ItemT]) -> None:
        policy = self.pagination
        caps = source.capabilities
        if policy.mode == "numbered" and not caps.jumpable:
            message = "numbered pagination requires arbitrary offset access"
            raise ValueError(message)

        if policy.controls in (nav.jump, nav.select):
            if policy.mode == "windows" or not caps.jumpable or (policy.mode == "auto" and not caps.fixed_groups):
                message = "page controls require numbered pagination; use nav.steps for windows"
                raise ValueError(message)
            if policy.controls is nav.select and (caps.count is not CountPrecision.EXACT or caps.optional_count):
                message = "a page menu requires an exact total"
                raise ValueError(message)

    @property
    def page_size(self) -> int:
        return self._page_size

    @property
    def numbered(self) -> bool:
        return self.pagination.mode == "numbered" or (
            self.pagination.mode == "auto"
            and self.source.capabilities.fixed_groups
            and self.source.capabilities.jumpable
        )

    @property
    def capabilities(self) -> SourceCapabilities:
        return replace(self.source.capabilities, fixed_groups=self.numbered, jumpable=self.numbered)

    @property
    def page(self) -> int | None:
        if self.snapshot is None or not self.numbered:
            return None
        return self.snapshot.loaded.position.offset // self.page_size + 1

    @property
    def total_pages(self) -> int | None:
        if self.snapshot is None:
            return None
        return self.capabilities.group_count(self.snapshot.loaded.batch, self.page_size)

    @property
    def can_next(self) -> bool:
        return self.snapshot is not None and (
            self.displayed.part + 1 < self.displayed.parts or self.snapshot.loaded.batch.has_next
        )

    @property
    def can_previous(self) -> bool:
        return self.snapshot is not None and (self.displayed.part > 0 or self.snapshot.loaded.batch.has_previous)

    def next(self) -> None:
        """Advance one rendered part, fetching the next batch at the boundary."""
        current = self.snapshot
        if current is None:
            return
        if self.displayed.part + 1 < self.displayed.parts:
            self._publish(BrowseSnapshot(current.loaded, part=self.displayed.part + 1))
        elif current.loaded.batch.has_next:
            self._start(_Request(current, "next"))

    def previous(self) -> None:
        """Go back one rendered part, fetching the previous batch at the boundary."""
        current = self.snapshot
        if current is None:
            return
        if self.displayed.part > 0:
            self._publish(BrowseSnapshot(current.loaded, part=self.displayed.part - 1))
        elif current.loaded.batch.has_previous:
            self._start(_Request(current, "previous"))

    def first(self) -> None:
        self.go_to_page(1)

    def last(self) -> None:
        if self.total_pages is None:
            message = "Jumping to the last page requires an exact page count"
            raise ValueError(message)
        self.go_to_page(max(1, self.total_pages))

    def refresh(self, *, discard: bool = False) -> None:
        """Reload the current page, superseding any earlier read.

        Use discard after a mutation invalidates the displayed rows. Drop focus
        and retire their controls immediately, keeping the page address for retry.
        """
        if callable(self._source):
            return
        current = self.snapshot
        if discard and current is not None:
            with transaction():
                self._accepted = None
                self.revision += 1
                self._start(_Request(None, "refresh", position=current.loaded.position))
            return
        if current is None:
            # Until the first batch arrives, the request owns the starting position or item.
            pending = self._request or _Request(None, "refresh")
            request = replace(pending, sequence=next(navigation_sequence))
        else:
            target = current.anchor if self.displayed.sequence <= current.sequence else None
            target = current.focus or target or self._anchor()
            request = _Request(current, "refresh", target=target)
        self._start(request, force=True)

    def go_to_page(self, page: int, *, size: int | None = None) -> None:
        """Request a one-based page, optionally changing the group size in the same fetch."""
        if type(page) is not int or page < 1 or not self.numbered:
            message = "Page navigation requires numbered pagination and a positive page"
            raise ValueError(message)
        size = self.page_size if size is None else size
        self.pagination.check_size(size)
        self._start(_Request(self.snapshot, "seek", Position(offset=(page - 1) * size), size=size))

    def _anchor(self) -> str | None:
        if self.snapshot is None or not (keys := self.snapshot.loaded.keys):
            return None
        return keys[min(self.displayed.first, len(keys) - 1)]

    def resize(self, size: int) -> None:
        """Keep the first visible item when the source accepts arbitrary offsets."""
        self.pagination.check_size(size)
        if size == self.page_size:
            return
        offset = 0
        target = None
        if self.source.capabilities.jumpable and self.snapshot is not None:
            offset = self.snapshot.loaded.position.offset + self.displayed.first
            target = self._anchor()
        self._start(
            _Request(
                self.snapshot,
                "seek",
                Position(offset=offset // size * size),
                target,
                size,
            )
        )

    def reveal(self, key: str) -> None:
        """Show the overview part containing this identity, loading its group when necessary."""
        current = self.snapshot
        if current is not None and key in current.loaded.keys:
            self._publish(BrowseSnapshot(current.loaded, anchor=key))
        elif isinstance(self.source, Locatable):
            self._start(_Request(current, "reveal", target=key))
        else:
            message = "revealing an unloaded item requires a source locator"
            raise ValueError(message)

    async def restore_focus(self, key: str) -> ItemT | None:
        """Reopen a saved detail in a loaded collection, locating its page if needed.

        Leave the overview intact if the item is gone or a newer navigation won.
        Use `open` for items already in the current batch.
        """
        current = self.snapshot
        if current is None:
            return None
        if key in current.loaded.keys:
            self.open(key)
        else:
            request = _Request(current, "reveal", target=key)
            operation = self.operation
            candidate = await request.resolve(self._loader())
            if (
                self.snapshot is not current
                or self.operation is not operation
                or self.displayed.sequence > request.sequence
                or candidate.notice == "removed"
            ):
                return None
            self._publish(replace(candidate, focus=key))
        return self.focused_item

    def open(self, key: str) -> None:
        """Open an item in the current batch."""
        current = self.snapshot
        if current is not None and key in current.loaded.keys:
            self._publish(replace(current, focus=key, notice=None))

    def back(self) -> None:
        """Return to the overview part containing the focused item."""
        if (key := self.focus) is not None:
            self.reveal(key)
        elif self._accepted is not None and self._accepted[0].focus is not None and self.snapshot is not None:
            # The focused row is missing. Accept that, so it stays closed if the row returns.
            self._publish(self.snapshot)

    def can_step(self, direction: Literal[-1, 1]) -> bool:
        current = self.snapshot
        if current is None or current.focus_index is None:
            return False
        if 0 <= current.focus_index + direction < len(current.loaded.keys):
            return True
        batch = current.loaded.batch
        return batch.has_next if direction == 1 else batch.has_previous

    def step(self, direction: Literal[-1, 1]) -> None:
        """Open the previous or next detail, loading a neighboring batch if needed."""
        current = self.snapshot
        if current is None or current.focus_index is None or not self.can_step(direction):
            return
        index = current.focus_index + direction
        if 0 <= index < len(current.loaded.keys):
            self._publish(replace(current, focus=current.loaded.keys[index], notice=None))
        else:
            movement: _Movement = "previous" if direction == -1 else "next"
            self._start(_Request(current, movement, target=current.focus))

    def retry(self) -> None:
        if not self.busy and self._request is not None:
            self._start(replace(self._request, sequence=next(navigation_sequence)))

    def _publish(self, snapshot: BrowseSnapshot[ItemT], source: BatchSource[ItemT] | None = None) -> None:
        """Accept a snapshot, naming the source it was read from if that may have changed since."""
        with transaction():
            if self.snapshot is None or self.snapshot.focus != snapshot.focus:
                self.visit += 1
            self.displayed = pages.ReadingPosition()
            self._accepted = (snapshot, source or self.source)
            self.revision += 1
            self.operation = None
            self._request = None

    def _loader(self, size: int | None = None) -> BatchLoader[ItemT]:
        return BatchLoader(self.source, size or self.page_size, self.identity, numbered=self.numbered)

    def _start(self, request: _Request[ItemT], *, force: bool = False) -> None:
        # A local collection already has all its rows. Scheduling an operation
        # would deliver a loading screen and immediately replace it with the list.
        if request.base is None and request.movement == "refresh" and isinstance(self.source, ListSource):
            batch = self.source.window(request.position or ORIGIN, self.page_size, numbered=self.numbered)
            self.replace(batch)
            return
        if not force and request.movement in ("previous", "next", "seek") and self.busy and self._request == request:
            return
        with transaction() as tx:
            loader = self._loader(request.size)
            read = PreparedRead(lambda: request.resolve(loader)) if loader.source.capabilities.prefetch else None

            async def resolve(_progress: ProgressReporter[None]) -> None:
                candidate = await read() if read is not None else await request.resolve(loader)
                with execution.start_transaction("browse.accept"):
                    if self.operation is not execution:
                        return
                    # An event may have revealed a local row while the locator was running.
                    if self.displayed.sequence > request.sequence:
                        self.operation = None
                        self._request = None
                        return
                    if request.size is not None:
                        self._page_size = request.size
                    self._publish(candidate, loader.source)

            execution = OperationDefinition(resolve, name="browse.move", initial=None).start(
                caused_by=tx.context, preparation=read
            )
            self._request = request
            self.operation = execution


@dataclass(frozen=True, slots=True)
class _Request[ItemT]:
    """Resolve a navigation command against the batch it started from."""

    base: BrowseSnapshot[ItemT] | None
    movement: _Movement
    position: Position | None = None
    target: str | None = None
    size: int | None = None
    sequence: int = field(default_factory=navigation_sequence.__next__, compare=False)

    async def resolve(self, loader: BatchLoader[ItemT]) -> BrowseSnapshot[ItemT]:
        base = self.base
        if self.movement in ("previous", "next"):
            assert base is not None
            backward = self.movement == "previous"
            neighbor = await self._neighbor(loader, base.loaded, backward=backward, focus=self.target)
            if neighbor is not None:
                return neighbor
            # Data may have disappeared after the displayed source advertised another batch.
            old = base.loaded.batch
            batch = replace(old, previous=None) if backward else replace(old, next=None)
            return replace(base, loaded=replace(base.loaded, batch=batch), notice="end")

        target = self.target
        if self.movement == "reveal":
            assert target is not None
            found = await self._locate(loader, target)
            if found is not None:
                return BrowseSnapshot(found, anchor=target, sequence=self.sequence)
            if base is None:
                raise LookupError(target)
            return replace(base, notice="removed")

        current = base.loaded if base is not None else None
        loaded = await loader.load(self.position, previous=current)
        assert loaded is not None
        if not loaded.batch.items:
            # Empty lists have no paging controls. Look for reachable rows before
            # reporting no results, including when a refresh lost the last window.
            for backward in (False, True):
                neighbor = await self._neighbor(loader, loaded, backward=backward)
                if neighbor is not None:
                    found = neighbor.loaded
                    # Do not offer a trip back through a known empty tail.
                    if backward:
                        found = replace(found, batch=replace(found.batch, next=None))
                    elif not loaded.batch.has_previous:
                        found = replace(found, batch=replace(found.batch, previous=None))
                    loaded = found
                    break
        if target is not None and target not in loaded.keys:
            # An insertion or deletion may have pushed the anchor onto another page.
            found = await self._refind(loader, target, loaded)
            if found is not None:
                loaded = found
            elif current is not None:
                target = recover_anchor(target, current.keys, set(loaded.keys))
        focus = base.focus if base is not None and self.movement == "refresh" else None
        removed = focus is not None and focus not in loaded.keys
        return BrowseSnapshot(
            loaded,
            None if removed else focus,
            anchor=target,
            notice="removed" if removed else None,
            sequence=self.sequence,
        )

    @staticmethod
    async def _locate(loader: BatchLoader[ItemT], key: str) -> LoadedBatch[ItemT] | None:
        source = loader.source
        if not isinstance(source, Locatable):
            return None
        position = await source.locate(key, loader.identity, loader.fetch_size)
        if position is None:
            return None
        loaded = await loader.load(position)
        # The source may have changed again between locating and fetching.
        return loaded if loaded is not None and key in loaded.keys else None

    async def _refind(
        self, loader: BatchLoader[ItemT], key: str, fetched: LoadedBatch[ItemT]
    ) -> LoadedBatch[ItemT] | None:
        """Recover a missing row without scanning the collection."""
        source = loader.source
        caps = source.capabilities
        total = fetched.batch.item_count if caps.count is CountPrecision.EXACT else None
        if total == 0:
            return None
        if isinstance(source, Locatable):
            return await self._locate(loader, key)
        if self.base is None or not caps.jumpable or not (loader.numbered or caps.fixed_groups):
            return None

        # Without a locator, check the old page and the one a prefix insertion
        # or deletion would move this row to. Never repeat the read just made.
        previous = self.base.loaded
        offsets = [previous.position.offset // loader.fetch_size * loader.fetch_size]
        old_total = previous.batch.item_count
        if old_total is not None and total is not None:
            shifted = max(0, previous.position.offset + previous.keys.index(key) + total - old_total)
            offsets.append(shifted // loader.fetch_size * loader.fetch_size)
        for offset in dict.fromkeys(offsets):
            if offset == fetched.position.offset or (total is not None and offset >= total):
                continue
            candidate = await loader.load(Position(offset=offset))
            if candidate is not None and key in candidate.keys:
                return candidate
        return None

    async def _neighbor(
        self,
        loader: BatchLoader[ItemT],
        current: LoadedBatch[ItemT],
        *,
        backward: bool,
        focus: str | None = None,
    ) -> BrowseSnapshot[ItemT] | None:
        """Skip empty windows and, when stepping in detail, overlap with the focused item."""
        capabilities = loader.source.capabilities
        part = -1 if backward else 0
        seen = {current.position}
        batch = current.batch
        reconciled = False
        while (address := batch.previous if backward else batch.next) is not None:
            if address in seen or len(seen) > 32:
                msg = "source navigation repeated an address or exceeded 32 empty batches"
                raise ValueError(msg)
            seen.add(address)
            loaded = await loader.load(address)
            assert loaded is not None
            batch = loaded.batch
            if capabilities.count is CountPrecision.EXACT and batch.item_count == 0:
                return BrowseSnapshot(loaded, notice="removed" if focus is not None else "end", sequence=self.sequence)
            if not batch.items:
                continue
            if focus is None:
                return BrowseSnapshot(loaded, part=part, sequence=self.sequence)
            cached = None
            if (
                not reconciled
                and (loader.numbered or capabilities.fixed_groups)
                and focus not in loaded.keys
                and (
                    loaded.position.offset != address.offset
                    or (
                        capabilities.count is CountPrecision.EXACT
                        and batch.item_count is not None
                        and current.batch.item_count is not None
                        and batch.item_count != current.batch.item_count
                    )
                    or not set(current.keys).isdisjoint(loaded.keys)
                )
            ):
                # A still-valid page number can now begin several rows beyond
                # the intended neighbor. Step from the focused identity instead.
                found = await self._refind(loader, focus, loaded)
                if found is None:
                    return BrowseSnapshot(loaded, notice="removed", sequence=self.sequence)
                cached, loaded = loaded, found
                batch = loaded.batch
                seen = {loaded.position}
                reconciled = True

            if focus not in loaded.keys:
                return BrowseSnapshot(loaded, loaded.keys[-1 if backward else 0], part=part, sequence=self.sequence)
            index = loaded.keys.index(focus) + (-1 if backward else 1)
            if 0 <= index < len(loaded.keys):
                return BrowseSnapshot(loaded, loaded.keys[index], part=part, sequence=self.sequence)
            following = batch.previous if backward else batch.next
            if following is None:
                return BrowseSnapshot(loaded, focus, notice="end", sequence=self.sequence)
            if (
                cached is not None
                and following.offset == cached.position.offset
                and cached.batch.item_count == batch.item_count
            ):
                return BrowseSnapshot(cached, cached.keys[-1 if backward else 0], part=part, sequence=self.sequence)
            reconciled = True
        return None


__all__ = ["BrowseSession", "BrowseSnapshot", "LiveRows"]
