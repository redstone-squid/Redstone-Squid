"""Own a collection's loaded batch and focused item as one browsing session.

Commands are relative to a displayed revision. Fetches produce candidates and
publish them in a fresh action only if that revision is still current. Components
observe `operation.status` to let their host schedule work and show progress.
"""

from collections.abc import Callable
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

type Movement = Literal["refresh", "previous", "next", "seek", "previous-item", "next-item", "reveal"]


@dataclass(frozen=True, slots=True)
class BrowseSnapshot[ItemT]:
    """One accepted batch, with an optional focused item."""

    loaded: LoadedBatch[ItemT]
    focus: str | None = None
    anchor: str | None = None
    part: int = 0
    notice: Literal["removed", "end"] | None = None
    sequence: int = field(default_factory=navigation_sequence.__next__)


@dataclass(frozen=True, slots=True)
class _Request[ItemT]:
    source: BatchSource[ItemT]
    base: BrowseSnapshot[ItemT] | None
    movement: Movement
    position: Position | None = None
    target: str | None = None
    size: int | None = None
    sequence: int = field(default_factory=navigation_sequence.__next__, compare=False)


class BrowseSession[ItemT](Reactive):
    """Reusable browsing state, independent of detail rendering and frontend events.

    A source instance identifies one collection, including its filters and ordering.
    Replace it with `reset` when those change. Pass the rendered `revision` to commands
    so an old control cannot move a newer collection. Forward-only sources still allow
    stepping backwards within their currently loaded batch.
    """

    displayed: pages.ReadingPosition = state(opaque=True)
    snapshot: BrowseSnapshot[ItemT] | None = state(None, opaque=True)
    _page_size: int = state()
    revision: int = state(0)
    visit: int = state(0)
    operation: OperationExecution[None, None] | None = state(None, opaque=True)
    _request: _Request[ItemT] | None = state(None, opaque=True)
    source: BatchSource[ItemT] = state(opaque=True)

    def __init__(
        self,
        source: BatchSource[ItemT],
        *,
        identity: Callable[[ItemT], str],
        pagination: pages.Pagination | None = None,
        initial: Batch[ItemT] | None = None,
        initial_position: Position | None = None,
    ) -> None:
        self.pagination = pagination or pages.auto()
        self.displayed = pages.ReadingPosition()
        self._validate_source(source)
        self.source = source
        self.identity = identity
        self._page_size = self.pagination.size
        if initial is None:
            self._start(_Request(source, None, "refresh", initial_position))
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
    def focus(self) -> str | None:
        return None if self.snapshot is None else self.snapshot.focus

    @property
    def focused_item(self) -> ItemT | None:
        current = self.snapshot
        if current is None or current.focus is None:
            return None
        return current.loaded.batch.items[current.loaded.keys.index(current.focus)]

    @property
    def busy(self) -> bool:
        return self.operation is not None and isinstance(self.operation.status, Pending)

    def replace(self, batch: Batch[ItemT]) -> None:
        """Seed an already fetched overview and supersede any in-flight request."""
        self.capabilities.validate(batch, self.page_size)
        self._publish(BrowseSnapshot(LoadedBatch.from_batch(batch, self.identity)))

    def reset(self, source: BatchSource[ItemT]) -> None:
        """Start a different collection without retaining its predecessor's focus."""
        self._validate_source(source)
        with transaction():
            self.source = source
            self.visit += 1
            self.snapshot = None
            self.revision += 1
            self._start(_Request(source, None, "refresh"))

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
            if policy.controls is nav.select and caps.count is not CountPrecision.EXACT:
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
        self.move("next", revision=self.revision)

    def previous(self) -> None:
        self.move("previous", revision=self.revision)

    def first(self) -> None:
        self.go_to_page(1)

    def last(self) -> None:
        if self.total_pages is None:
            message = "Jumping to the last page requires an exact page count"
            raise ValueError(message)
        self.go_to_page(max(1, self.total_pages))

    def refresh(self) -> None:
        self.move("refresh", revision=self.revision)

    def go_to_page(self, page: int, *, size: int | None = None) -> None:
        """Request a one-based page, optionally changing the group size in the same fetch."""
        if page < 1 or not self.numbered:
            message = "Page navigation requires numbered pagination and a positive page"
            raise ValueError(message)
        size = self.page_size if size is None else size
        self._check_size(size)
        self._start(_Request(self.source, self.snapshot, "seek", Position(offset=(page - 1) * size), size=size))

    def _check_size(self, size: int) -> None:
        if size < 1 or (self.pagination.maximum is not None and size > self.pagination.maximum):
            message = "page size must be positive and within the configured maximum"
            raise ValueError(message)

    def _anchor(self) -> str | None:
        if self.snapshot is None or not (keys := self.snapshot.loaded.keys):
            return None
        return keys[min(self.displayed.first, len(keys) - 1)]

    def resize(self, size: int, *, revision: int | None = None) -> None:
        """Keep the first visible item when the source accepts arbitrary offsets."""
        self._check_size(size)
        if (revision is not None and revision != self.revision) or size == self.page_size:
            return
        offset = 0
        target = None
        if self.source.capabilities.jumpable and self.snapshot is not None:
            offset = self.snapshot.loaded.position.offset + self.displayed.first
            target = self._anchor()
        self._start(
            _Request(
                self.source,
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
            self._start(_Request(self.source, current, "reveal", target=key))
        else:
            message = "revealing an unloaded item requires a source locator"
            raise ValueError(message)

    async def restore_focus(self, key: str) -> ItemT | None:
        """Reopen a saved detail in a loaded collection, locating its page if needed.

        Leave the overview intact if the item is gone or a newer navigation won.
        For a selection from the displayed page use `open` with its revision.
        """
        current = self.snapshot
        if current is None:
            return None
        if key in current.loaded.keys:
            self.open(key, revision=self.revision)
        else:
            if not isinstance(self.source, Locatable):
                return None
            request = _Request(self.source, current, "reveal", target=key)
            operation = self.operation
            candidate = await self._resolve(request)
            if (
                self.snapshot is not current
                or self.operation is not operation
                or self.displayed.sequence > request.sequence
                or candidate.notice == "removed"
            ):
                return None
            self._publish(replace(candidate, focus=key))
        return self.focused_item

    def open(self, key: str, *, revision: int) -> None:
        current = self.snapshot
        if revision != self.revision or current is None:
            return
        if key in current.loaded.keys:
            self._publish(replace(current, focus=key, notice=None))

    def back(self, *, revision: int) -> None:
        """Close the focused detail, preserving page navigation already in the overview."""
        if revision != self.revision or self.snapshot is None or self.snapshot.focus is None:
            return
        self.reveal(self.snapshot.focus)

    def can_step(self, direction: Literal[-1, 1]) -> bool:
        current = self.snapshot
        if current is None or current.focus is None:
            return False
        keys = current.loaded.keys
        index = keys.index(current.focus)
        if 0 <= index + direction < len(keys):
            return True
        batch = current.loaded.batch
        return batch.has_next if direction == 1 else self.source.capabilities.backward and batch.has_previous

    def move(self, movement: Movement, *, revision: int, position: Position | None = None) -> None:
        """Request a movement from a displayed revision; repeated pending clicks coalesce."""
        if revision != self.revision:
            return
        current = self.snapshot
        if movement in ("previous-item", "next-item"):
            direction = -1 if movement == "previous-item" else 1
            if current is None or current.focus is None or not self.can_step(direction):
                return
            keys = current.loaded.keys
            index = keys.index(current.focus)
            if 0 <= index + direction < len(keys):
                self.open(keys[index + direction], revision=revision)
                return
        elif movement in ("previous", "next"):
            if current is None:
                return
            part = self.displayed.part + (-1 if movement == "previous" else 1)
            if 0 <= part < self.displayed.parts:
                self._publish(BrowseSnapshot(current.loaded, part=part))
                return
            batch = current.loaded.batch
            if movement == "previous" and not (self.source.capabilities.backward and batch.has_previous):
                return
            if movement == "next" and not batch.has_next:
                return
        elif movement == "seek" and (not self.source.capabilities.jumpable or position is None):
            return
        target = None
        if current is not None and movement == "refresh":
            target = current.anchor if self.displayed.sequence <= current.sequence else None
            target = target or self._anchor()
        self._start(_Request(self.source, current, movement, position, target))

    def retry(self, *, revision: int) -> None:
        if revision == self.revision and not self.busy and self._request is not None:
            self._start(self._request)

    def _publish(self, snapshot: BrowseSnapshot[ItemT]) -> None:
        with transaction():
            if self.snapshot is None or self.snapshot.focus != snapshot.focus:
                self.visit += 1
            self.displayed = pages.ReadingPosition()
            self.snapshot = snapshot
            self.revision += 1
            self.operation = None
            self._request = None

    def _start(self, request: _Request[ItemT]) -> None:
        # A local collection already has all its rows. Scheduling an operation
        # would deliver a loading screen and immediately replace it with the list.
        if request.base is None and request.movement == "refresh" and isinstance(request.source, ListSource):
            batch = request.source.window(request.position or ORIGIN, self.page_size, numbered=self.numbered)
            self.replace(batch)
            return
        if self.busy and self._request == request and request.movement != "reveal":
            return
        with transaction() as tx:
            read = PreparedRead(lambda: self._resolve(request)) if request.source.capabilities.prefetch else None

            async def resolve(_progress: ProgressReporter[None]) -> None:
                candidate = await read() if read is not None else await self._resolve(request)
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
                    self._publish(candidate)

            execution = OperationDefinition(resolve, name="browse.move", initial=None).start(
                caused_by=tx.context, preparation=read
            )
            self._request = request
            self.operation = execution

    async def _neighbor(
        self,
        loader: BatchLoader[ItemT],
        current: LoadedBatch[ItemT],
        *,
        backward: bool,
        focus: str | None = None,
    ) -> tuple[LoadedBatch[ItemT], str | None] | None:
        """Skip empty windows and, when stepping in detail, overlap with the focused item."""
        seen = {current.position}
        batch = current.batch
        while (address := batch.previous if backward else batch.next) is not None:
            if address in seen or len(seen) > 32:
                msg = "source navigation repeated an address or exceeded 32 empty batches"
                raise ValueError(msg)
            seen.add(address)
            loaded = await loader.load(address)
            assert loaded is not None
            batch = loaded.batch
            if not batch.items:
                continue
            if focus is None:
                return loaded, None
            keys = loaded.keys
            index = len(keys) - 1 if backward else 0
            if focus in keys:
                index = keys.index(focus) + (-1 if backward else 1)
            if 0 <= index < len(keys):
                return loaded, keys[index]
        return None

    async def _resolve(self, request: _Request[ItemT]) -> BrowseSnapshot[ItemT]:
        size = request.size or self.page_size
        loader = BatchLoader(request.source, size, self.identity)
        base = request.base
        current = None if base is None else base.loaded
        movement = request.movement
        enforce_groups = self.pagination.mode == "numbered" and not request.source.capabilities.fixed_groups
        if base is not None and movement in ("previous", "previous-item", "next", "next-item"):
            backward = movement in ("previous", "previous-item")
            neighbor = await self._neighbor(
                loader, base.loaded, backward=backward, focus=base.focus if movement.endswith("-item") else None
            )
            if neighbor is not None:
                loaded, focus = neighbor
                if enforce_groups:
                    replace(request.source.capabilities, fixed_groups=True).validate(loaded.batch, size)
                return BrowseSnapshot(loaded, focus, part=-1 if backward else 0)
            # Data may have disappeared after the displayed source advertised another batch.
            old = base.loaded.batch
            batch = replace(old, previous=None) if backward else replace(old, next=None)
            return replace(base, loaded=replace(base.loaded, batch=batch), notice="end")
        position = request.position
        target = request.target
        if movement == "reveal" and target is not None and isinstance(request.source, Locatable):
            position = await request.source.locate(target, self.identity, size)
            if position is None:
                if base is None:
                    raise LookupError(target)
                return replace(base, notice="removed")
        loaded = await loader.load(position, previous=current)
        assert loaded is not None
        if enforce_groups:
            # Window sources may clamp an out-of-range request to the last item.
            # Numbered pages need the complete group containing that item.
            if loaded.position.offset % size:
                loaded = await loader.load(Position(offset=loaded.position.offset // size * size))
                assert loaded is not None
            replace(request.source.capabilities, fixed_groups=True).validate(loaded.batch, size)
        elif not loaded.batch.items:
            # Empty lists have no paging controls. Look for reachable rows before
            # reporting no results, including when a refresh lost the last window.
            for backward in (False, True):
                neighbor = await self._neighbor(loader, loaded, backward=backward)
                if neighbor is not None:
                    found, _ = neighbor
                    # Do not offer a trip back through a known empty tail.
                    if backward:
                        found = replace(found, batch=replace(found.batch, next=None))
                    elif not loaded.batch.has_previous:
                        found = replace(found, batch=replace(found.batch, previous=None))
                    loaded = found
                    break
        keys = loaded.keys
        if target is not None and target not in keys:
            if movement == "reveal":
                return replace(base, notice="removed") if base else BrowseSnapshot(loaded, notice="removed")
            previous = current.keys if current else ()
            target = recover_anchor(target, previous, set(keys))
        focus = base.focus if base is not None and movement == "refresh" else None
        removed = focus is not None and focus not in keys
        return BrowseSnapshot(
            loaded,
            None if removed else focus,
            anchor=target,
            notice="removed" if removed else None,
            sequence=request.sequence,
        )


__all__ = ["BrowseSession", "BrowseSnapshot"]
