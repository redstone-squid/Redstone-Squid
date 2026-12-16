"""Browsing through mounted Discord actions."""

import anyio
import pytest

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui.ext.discord.messages.reconciliation import _MessageReconciliation
from squid_ui.ext.discord.testing import interaction_harness, stage
from squid_ui.sources import Batch, ListSource, Position, SourceCapabilities


async def test_a_quick_detail_load_answers_the_selection_with_its_edit() -> None:
    interaction = interaction_harness()
    browser = widgets.Browser(ListSource(("a", "b")), identity=str, label=str, detail=lambda item: f"Detail {item}")
    async with stage(browser) as staged:
        await staged.root.dispatch("browser.open", interaction, ["b"])
        assert "Detail b" in staged.texts()
        interaction.response.edit_message.assert_awaited_once()
        interaction.response.defer.assert_not_awaited()


async def test_detail_steps_cross_windows_and_return_to_the_containing_overview() -> None:
    browser = widgets.Browser(
        ListSource(("a", "b", "c")),
        identity=str,
        label=str,
        detail=lambda item: f"Detail {item}",
        pagination=ui.pages.auto(size=2),
    )
    async with stage(browser) as staged:
        await staged.select("browser.open", ["b"])
        assert "Detail b" in staged.texts()
        await staged.press("browser.item-next")
        assert "Detail c" in staged.texts()
        await staged.press("browser.item-previous")
        assert "Detail b" in staged.texts()
        await staged.press("browser.back")
        assert staged.has_text("a")


async def test_back_reveals_the_focused_item_without_overriding_later_layout_page_turns() -> None:
    browser = _long_entries()
    async with stage(browser) as staged:
        await staged.select("browser.open", ["0"])
        for _ in range(7):
            await staged.press("browser.item-next")
        assert "Detail 7" in staged.texts()
        await staged.press("browser.back")
        assert staged.has_text("Entry 7:")
        before = browser.session.displayed.part
        assert before > 0
        await staged.press(selector='Button[label="Previous"]')
        assert browser.session.displayed.part == before - 1


async def test_back_during_a_boundary_fetch_does_not_reopen_the_fetched_detail() -> None:
    class Source:
        capabilities = SourceCapabilities(backward=True)

        def __init__(self) -> None:
            self.started = anyio.Event()
            self.release = anyio.Event()

        async def fetch(self, position: Position, fetch_size: int) -> Batch[str]:
            if position.anchor is None:
                return Batch(Position(), ("a",), next=Position("b"))
            self.started.set()
            await self.release.wait()
            return Batch(Position("b"), ("b",), previous=Position())

    source = Source()
    browser = widgets.Browser(
        source, identity=str, label=str, detail=lambda item: f"Detail {item}", pagination=ui.pages.auto(size=1)
    )
    async with stage(browser) as staged:
        await staged.select("browser.open", ["a"])
        with anyio.fail_after(3):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(staged.press, "browser.item-next")
                await source.started.wait()
                tasks.start_soon(staged.press, "browser.back")
                await anyio.wait_all_tasks_blocked()
                assert browser.session.focus is None
                source.release.set()
        assert browser.session.snapshot is not None
        assert browser.session.snapshot.loaded.batch.items == ("a",)
        assert not staged.has_text("Detail")


async def test_failed_back_delivery_keeps_the_reveal_pending_for_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    browser = _long_entries()
    async with stage(browser) as staged:
        await staged.select("browser.open", ["0"])
        for _ in range(7):
            await staged.press("browser.item-next")
        previous = dict(staged.root.presentation.cursors)
        with monkeypatch.context() as patch:

            async def failed_delivery(*args: object, **kwargs: object) -> None:
                raise RuntimeError("delivery failed")

            patch.setattr(_MessageReconciliation, "update", failed_delivery)
            with pytest.raises(RuntimeError, match="delivery failed"):
                await staged.press("browser.back")
        assert staged.root.presentation.cursors == previous
        assert browser.session.snapshot is not None and browser.session.snapshot.anchor == "7"
        assert "Detail 7" in staged.texts()
        await staged.root.refresh()
        assert staged.has_text("Entry 7:")
        assert not staged.root.presentation.pending_reveals


def _long_entries(**options: object) -> widgets.Browser[str]:
    # Eight entries of about 1200 characters need three messages of 4000.
    return widgets.Browser(
        ListSource(tuple(str(index) for index in range(8))),
        identity=str,
        label=str,
        summary=lambda item: f"Entry {item}: " + "content " * 150,
        detail=lambda item: f"Detail {item}",
        pagination=ui.pages.auto(size=8),
        **options,  # type: ignore[arg-type]
    )


async def test_a_page_too_big_for_one_message_continues_in_the_next() -> None:
    async with stage(_long_entries(), max_messages=3) as staged:
        assert all(staged.has_text(f"Entry {index}:") for index in range(8))
        assert not staged.has_text("Page too big to fit")
        assert len(staged.root._presenter.publication.continuations) == 2


async def test_a_page_that_cannot_fit_is_split_and_says_so() -> None:
    async with stage(_long_entries()) as staged:
        assert staged.has_text("Page too big to fit · part 1 of")
        assert not staged.has_text("Entry 7:")


async def test_a_page_that_may_shorten_fits_in_one_message() -> None:
    async with stage(_long_entries(overflow=widgets.PageOverflow.SHORTEN)) as staged:
        assert all(staged.has_text(f"Entry {index}:") for index in range(8))
        assert staged.has_text("…")
        assert not staged.has_text("Page too big to fit")
