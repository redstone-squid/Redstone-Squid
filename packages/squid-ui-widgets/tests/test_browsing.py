"""Collection focus and async movement share one accepted revision."""

import asyncio

import anyio
import pytest

import squid_ui as ui
from squid_reactivity import Reactive, state, transaction
from squid_ui.sources import Batch, ListSource, Position, SourceCapabilities
from squid_ui_widgets.browsing import BrowseSession


async def settle[ItemT](session: BrowseSession[ItemT]) -> None:
    execution = session.operation
    if execution is not None:
        await execution


async def test_item_steps_cross_windows_and_back_returns_to_the_containing_window() -> None:
    session = BrowseSession(ListSource(("a", "b", "c")), identity=str, pagination=ui.pages.auto(size=2))
    await settle(session)
    session.open("a")
    session.step(1)
    assert session.focused_item == "b"
    session.step(1)
    assert session.focused_item == "b"
    await settle(session)
    assert session.focused_item == "c"
    assert not session.can_step(1)
    assert session.can_step(-1)
    session.step(-1)
    await settle(session)
    assert session.focused_item == "b"
    session.back()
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


@pytest.mark.parametrize("replacement", ["back", "reset"])
async def test_a_late_result_cannot_reopen_detail_or_replace_a_new_collection(replacement: str) -> None:
    source = HeldSource()
    session = BrowseSession(source, identity=str, pagination=ui.pages.auto(size=1))
    await settle(session)
    session.open("a")
    session.step(1)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(settle, session)
        await source.started.wait()
        if replacement == "back":
            session.back()
        else:
            session.reset(ListSource(("x",)))
            await settle(session)
        source.release.set()
    assert session.snapshot is not None
    assert session.snapshot.focus is None
    assert session.snapshot.loaded.batch.items == (("a",) if replacement == "back" else ("x",))


async def test_a_rolled_back_navigation_action_does_not_start_work() -> None:
    session = BrowseSession(ListSource(("a", "b")), identity=str, pagination=ui.pages.auto(size=1))
    await settle(session)
    before = session.snapshot
    with pytest.raises(RuntimeError, match="rollback"), transaction():
        session.next()
        raise RuntimeError("rollback")
    assert session.operation is None
    assert session.snapshot is before


async def test_refresh_retains_the_detail_visit_until_the_focused_item_is_removed() -> None:
    class MutableSource:
        capabilities = SourceCapabilities(backward=True, offsets=True)
        items: tuple[str, ...] = ("a", "b")

        async def fetch(self, position: Position, fetch_size: int) -> Batch[str]:
            return Batch(Position(), self.items)

    source = MutableSource()
    session = BrowseSession(source, identity=str)
    await settle(session)
    session.open("b")
    visit = session.visit
    session.refresh()
    await settle(session)
    assert session.focused_item == "b" and session.visit == visit
    source.items = ("a",)
    session.refresh()
    await settle(session)
    assert session.snapshot is not None
    assert session.snapshot.focus is None and session.snapshot.notice == "removed"


class Rows(Reactive):
    items: tuple[str, ...] = state(("a", "b", "c", "d"))


async def test_live_rows_keep_the_place_without_loading() -> None:
    rows = Rows()
    session = BrowseSession(lambda: rows.items, identity=str, pagination=ui.pages.auto(size=2))
    session.next()
    # Rows that change during a page turn must not be replaced by the older page.
    rows.items = ("x", "y", "a", "b", "c", "d")
    await settle(session)
    session.open(session.items[0])
    opened = session.focused_item
    rows.items = ("w", *rows.items)
    assert session.operation is None
    assert session.focused_item == opened
    rows.items = tuple(item for item in rows.items if item != opened)
    assert session.focused_item is None
    assert session.items
    session.back()
    rows.items = ("a", "b", "c", "d")
    assert session.focused_item is None


async def test_numbered_seek_past_a_window_source_end_loads_the_complete_last_page() -> None:
    session = BrowseSession(ListSource(("a", "b", "c", "d")), identity=str, pagination=ui.pages.numbered(size=2))
    await settle(session)
    session.go_to_page(99)
    await settle(session)

    assert session.page == 2 and session.snapshot is not None
    assert session.snapshot.loaded.batch.items == ("c", "d")
