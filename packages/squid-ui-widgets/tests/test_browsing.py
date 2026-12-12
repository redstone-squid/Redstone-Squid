"""Collection focus and async movement share one accepted revision."""

import asyncio
from typing import override

import anyio
import pytest

import squid_ui as sl
from squid_reactivity import transaction
from squid_reactivity.operations import Failed
from squid_ui.sources import Batch, LoadedBatch, Position, SourceCapabilities, list_source
from squid_ui_widgets.browsing import BrowseSession


async def settle[ItemT](session: BrowseSession[ItemT]) -> None:
    execution = session.operation
    if execution is not None:
        await execution


async def test_item_steps_cross_windows_and_back_returns_to_the_containing_window() -> None:
    session = BrowseSession(list_source(("a", "b", "c")), identity=str, pagination=sl.pages.auto(size=2))
    await settle(session)
    session.open("a", revision=session.revision)
    session.move("next-item", revision=session.revision)
    assert session.focused_item == "b"
    session.move("next-item", revision=session.revision)
    assert session.focused_item == "b"
    await settle(session)
    assert session.focused_item == "c"
    assert not session.can_step(1)
    assert session.can_step(-1)
    session.move("previous-item", revision=session.revision)
    await settle(session)
    assert session.focused_item == "b"
    session.back(revision=session.revision)
    assert session.snapshot is not None
    assert session.snapshot.focus is None
    assert session.snapshot.loaded.batch.items == ("a", "b")


class HeldSource:
    capabilities = SourceCapabilities(backward=True)

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.fail = False
        self.requests: list[Position] = []

    async def fetch(self, position: Position, fetch_size: int) -> Batch[str]:
        self.requests.append(position)
        if position.anchor is None:
            return Batch(Position(), ("a",), next=Position("second"))
        self.started.set()
        await self.release.wait()
        if self.fail:
            raise RuntimeError("offline")
        return Batch(Position("second"), ("b",), previous=Position())


async def test_returning_to_the_overview_preserves_its_pending_page() -> None:
    session = BrowseSession(list_source(("a", "b")), identity=str, pagination=sl.pages.auto(size=1))
    await settle(session)
    session.move("next", revision=session.revision)
    session.back(revision=session.revision)
    await settle(session)
    assert session.snapshot is not None
    assert session.snapshot.loaded.batch.items == ("b",)


async def test_open_from_displayed_page_supersedes_pending_next() -> None:
    source = HeldSource()
    session = BrowseSession(source, identity=str, pagination=sl.pages.auto(size=1))
    await settle(session)
    revision = session.revision
    session.move("next", revision=revision)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(settle, session)
        await source.started.wait()
        session.open("a", revision=revision)
        source.release.set()
    assert session.focused_item == "a"


@pytest.mark.parametrize("replacement", ["back", "reset"])
async def test_a_late_result_cannot_reopen_detail_or_replace_a_new_collection(replacement: str) -> None:
    source = HeldSource()
    session = BrowseSession(source, identity=str, pagination=sl.pages.auto(size=1))
    await settle(session)
    session.open("a", revision=session.revision)
    session.move("next-item", revision=session.revision)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(settle, session)
        await source.started.wait()
        if replacement == "back":
            session.back(revision=session.revision)
        else:
            session.reset(list_source(("x",)))
            await settle(session)
        source.release.set()
    assert session.snapshot is not None
    assert session.snapshot.focus is None
    assert session.snapshot.loaded.batch.items == (("a",) if replacement == "back" else ("x",))


async def test_retry_preserves_the_original_destination_and_focus() -> None:
    source = HeldSource()
    source.release.set()
    source.fail = True
    session = BrowseSession(source, identity=str)
    await settle(session)
    session.open("a", revision=session.revision)
    session.move("next-item", revision=session.revision)
    with pytest.raises(RuntimeError, match="offline"):
        await settle(session)
    assert session.operation is not None and isinstance(session.operation.status, Failed)
    assert session.focused_item == "a"
    source.fail = False
    session.retry(revision=session.revision)
    await settle(session)
    assert session.focused_item == "b"
    assert source.requests[-2:] == [Position("second"), Position("second")]


async def test_stale_and_duplicate_clicks_cannot_skip_items() -> None:
    session = BrowseSession(list_source(("a", "b", "c")), identity=str, pagination=sl.pages.auto(size=1))
    await settle(session)
    session.open("a", revision=session.revision)
    revision = session.revision
    session.move("next-item", revision=revision)
    pending = session.operation
    session.move("next-item", revision=revision)
    assert session.operation is pending
    await settle(session)
    session.move("next-item", revision=revision)
    assert session.focused_item == "b"


async def test_a_rolled_back_navigation_action_does_not_start_work() -> None:
    session = BrowseSession(list_source(("a", "b")), identity=str, pagination=sl.pages.auto(size=1))
    await settle(session)
    before = session.snapshot
    with pytest.raises(RuntimeError, match="rollback"), transaction():
        session.move("next", revision=session.revision)
        raise RuntimeError("rollback")
    assert session.operation is None
    assert session.snapshot is before


async def test_forward_only_sources_still_allow_local_previous_item() -> None:
    source = HeldSource()
    source.capabilities = SourceCapabilities()
    session = BrowseSession(source, identity=str)
    session.replace(LoadedBatch(Batch(Position(), ("a", "b")), "ab"))
    session.open("b", revision=session.revision)
    assert session.can_step(-1)
    session.move("previous-item", revision=session.revision)
    assert session.focused_item == "a"
    assert not session.can_step(-1)


@pytest.mark.parametrize("page_size", [1, 2, 4])
@pytest.mark.parametrize("size", [0, 1, 7])
async def test_traversal_visits_each_item_once_in_both_directions(size: int, page_size: int) -> None:
    items = tuple(str(index) for index in range(size))
    session = BrowseSession(list_source(items), identity=str, pagination=sl.pages.auto(size=page_size))
    await settle(session)
    if not items:
        assert session.focus is None
        assert not session.can_step(-1) and not session.can_step(1)
        return
    session.open(items[0], revision=session.revision)
    forward = [session.focused_item]
    while session.can_step(1):
        session.move("next-item", revision=session.revision)
        await settle(session)
        forward.append(session.focused_item)
    backward = [session.focused_item]
    while session.can_step(-1):
        session.move("previous-item", revision=session.revision)
        await settle(session)
        backward.append(session.focused_item)
    assert forward == list(items)
    assert backward == list(reversed(items))


async def test_refresh_retains_the_detail_visit_until_the_focused_item_is_removed() -> None:
    class MutableSource:
        capabilities = SourceCapabilities(backward=True, offsets=True)
        items: tuple[str, ...] = ("a", "b")

        async def fetch(self, position: Position, fetch_size: int) -> Batch[str]:
            return Batch(Position(), self.items)

    source = MutableSource()
    session = BrowseSession(source, identity=str)
    await settle(session)
    session.open("b", revision=session.revision)
    visit = session.visit
    session.move("refresh", revision=session.revision)
    await settle(session)
    assert session.focused_item == "b" and session.visit == visit
    source.items = ("a",)
    session.move("refresh", revision=session.revision)
    await settle(session)
    assert session.snapshot is not None
    assert session.snapshot.focus is None and session.snapshot.notice == "removed"


@pytest.mark.parametrize("result", ["next", "end", "cycle", "overlap"])
async def test_boundary_fetches_handle_empty_and_overlapping_windows(result: str) -> None:
    class SparseSource:
        capabilities = SourceCapabilities()

        async def fetch(self, position: Position, fetch_size: int) -> Batch[str]:
            if position.anchor is None:
                return Batch(Position(), ("a",), next=Position("gap"))
            if position.anchor == "gap":
                continuation = None if result == "end" else Position("gap" if result == "cycle" else "b")
                return Batch(Position("gap"), ("a",) if result == "overlap" else (), next=continuation)
            return Batch(Position("b"), ("b",))

    session = BrowseSession(SparseSource(), identity=str)
    await settle(session)
    session.open("a", revision=session.revision)
    session.move("next-item", revision=session.revision)
    if result == "cycle":
        with pytest.raises(ValueError, match="repeated an address"):
            await settle(session)
        assert session.focused_item == "a"
    else:
        await settle(session)
        assert session.focused_item == ("a" if result == "end" else "b")
        assert not session.can_step(1)


async def test_resize_restarts_and_rejects_stale_controls() -> None:
    session = BrowseSession(list_source(("a", "b", "c", "d")), identity=str, pagination=sl.pages.auto(size=2))
    await settle(session)
    session.move("next", revision=session.revision)
    await settle(session)
    revision = session.revision
    session.resize(3, revision=revision)
    assert session.snapshot is not None
    await settle(session)
    assert session.snapshot is not None
    assert session.snapshot.loaded.batch.items == ("a", "b", "c")
    session.resize(1, revision=revision)
    assert session.page_size == 3
    session.move("next", revision=session.revision)
    await settle(session)
    assert session.snapshot.loaded.batch.items == ("d",)


@pytest.mark.parametrize("size", [0, -1])
def test_resize_rejects_nonpositive_sizes(size: int) -> None:
    session = BrowseSession(list_source(("a",)), identity=str)
    with pytest.raises(ValueError, match="positive"):
        session.resize(size, revision=session.revision)


async def test_numbered_navigation_retains_the_visible_item_on_resize() -> None:
    session = BrowseSession(
        list_source(tuple(map(str, range(150)))), identity=str, pagination=sl.pages.numbered(size=15)
    )
    await settle(session)
    session.go_to_page(5)
    await settle(session)
    assert session.page == 5 and session.total_pages == 10
    session.resize(10)
    await settle(session)
    assert session.page == 7 and session.snapshot is not None and session.snapshot.anchor == "60"
    session.reveal("missing")
    await settle(session)
    assert session.page == 7 and session.snapshot.notice == "removed"
    session.last()
    await settle(session)
    assert session.page == 15 and not session.can_next


async def test_window_controls_follow_tokens_and_reject_page_requests() -> None:
    class Events(sl.sources.CursorSource[str]):
        @override
        async def read(self, cursor: str | None, limit: int) -> sl.sources.Window[str]:
            if cursor == "later":
                return sl.sources.Window(("b",), previous="start")
            return sl.sources.Window(("a",), next="later")

    with pytest.raises(ValueError, match="numbered"):
        BrowseSession(Events(), identity=str, pagination=sl.pages.windows(controls=sl.nav.jump))
    session = BrowseSession(Events(), identity=str)
    await settle(session)
    assert session.page is None and session.can_next
    session.next()
    await settle(session)
    assert session.can_previous and not session.can_next
    session.previous()
    await settle(session)
    assert session.snapshot is not None and session.snapshot.loaded.batch.items == ("a",)


async def test_numbered_seek_past_a_window_source_end_loads_the_complete_last_page() -> None:
    session = BrowseSession(list_source(("a", "b", "c", "d")), identity=str, pagination=sl.pages.numbered(size=2))
    await settle(session)
    session.go_to_page(99)
    await settle(session)

    assert session.page == 2 and session.snapshot is not None
    assert session.snapshot.loaded.batch.items == ("c", "d")
