"""Browsing through mounted Discord actions."""

import anyio
import pytest

import squid_ui as sl
import squid_ui_widgets as sp
from squid_ui.ext.discord.messages.reconciliation import _MessageReconciliation
from squid_ui.ext.discord.testing import interaction_harness, stage
from squid_ui.sources import Batch, Position, SourceCapabilities, list_source


async def test_selection_is_acknowledged_before_building_the_detail() -> None:
    interaction = interaction_harness()

    def detail(item: str) -> str:
        interaction.response.defer.assert_awaited_once()
        return f"Detail {item}"

    browser = sp.Browser(list_source(("a", "b")), identity=str, label=str, detail=detail)
    async with stage(browser) as ui:
        await ui.root.dispatch("browser.open", interaction, ["b"])
        assert "Detail b" in ui.texts()


async def test_detail_steps_cross_windows_and_return_to_the_containing_overview() -> None:
    browser = sp.Browser(
        list_source(("a", "b", "c")),
        identity=str,
        label=str,
        detail=lambda item: f"Detail {item}",
        pagination=sl.pages.auto(size=2),
    )
    async with stage(browser) as ui:
        await ui.select("browser.open", ["b"])
        assert "Detail b" in ui.texts()
        await ui.press("browser.item-next")
        assert "Detail c" in ui.texts()
        await ui.press("browser.item-previous")
        assert "Detail b" in ui.texts()
        await ui.press("browser.back")
        assert "a" in " ".join(ui.texts())


async def test_back_reveals_the_focused_item_without_overriding_later_layout_page_turns() -> None:
    browser = _long_entries()
    async with stage(browser) as ui:
        await ui.select("browser.open", ["0"])
        for _ in range(7):
            await ui.press("browser.item-next")
        assert "Detail 7" in ui.texts()
        await ui.press("browser.back")
        assert any("Entry 7:" in text for text in ui.texts())
        before = browser.session.displayed.part
        assert before > 0
        await ui.press(selector='Button[label="Previous"]')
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
    browser = sp.Browser(
        source, identity=str, label=str, detail=lambda item: f"Detail {item}", pagination=sl.pages.auto(size=1)
    )
    async with stage(browser) as ui:
        await ui.select("browser.open", ["a"])
        with anyio.fail_after(3):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(ui.press, "browser.item-next")
                await source.started.wait()
                tasks.start_soon(ui.press, "browser.back")
                await anyio.wait_all_tasks_blocked()
                assert browser.session.focus is None
                source.release.set()
        assert browser.session.snapshot is not None
        assert browser.session.snapshot.loaded.batch.items == ("a",)
        assert not any("Detail" in text for text in ui.texts())


async def test_failed_back_delivery_keeps_the_reveal_pending_for_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    browser = _long_entries()
    async with stage(browser) as ui:
        await ui.select("browser.open", ["0"])
        for _ in range(7):
            await ui.press("browser.item-next")
        previous = dict(ui.root.presentation.cursors)
        with monkeypatch.context() as patch:

            async def failed_delivery(*args: object, **kwargs: object) -> None:
                raise RuntimeError("delivery failed")

            patch.setattr(_MessageReconciliation, "update", failed_delivery)
            with pytest.raises(RuntimeError, match="delivery failed"):
                await ui.press("browser.back")
        assert ui.root.presentation.cursors == previous
        assert browser.session.snapshot is not None and browser.session.snapshot.anchor == "7"
        assert "Detail 7" in ui.texts()
        await ui.root.refresh()
        assert any("Entry 7:" in text for text in ui.texts())
        assert not ui.root.presentation.pending_reveals


def _long_entries(**options: object) -> sp.Browser[str]:
    # Eight entries of about 1200 characters need three messages of 4000.
    return sp.Browser(
        list_source(tuple(str(index) for index in range(8))),
        identity=str,
        label=str,
        summary=lambda item: f"Entry {item}: " + "content " * 150,
        detail=lambda item: f"Detail {item}",
        pagination=sl.pages.auto(size=8),
        **options,  # type: ignore[arg-type]
    )


async def test_a_page_too_big_for_one_message_continues_in_the_next() -> None:
    async with stage(_long_entries(), max_messages=3) as ui:
        text = " ".join(ui.texts())
        assert all(f"Entry {index}:" in text for index in range(8))
        assert "Page too big to fit" not in text
        assert len(ui.root._presenter.publication.continuations) == 2


async def test_a_page_that_cannot_fit_is_split_and_says_so() -> None:
    async with stage(_long_entries()) as ui:
        text = " ".join(ui.texts())
        assert "Page too big to fit · part 1 of" in text
        assert "Entry 7:" not in text


async def test_a_page_that_may_shorten_fits_in_one_message() -> None:
    async with stage(_long_entries(overflow=sp.PageOverflow.SHORTEN)) as ui:
        text = " ".join(ui.texts())
        assert all(f"Entry {index}:" in text for index in range(8))
        assert "…" in text
        assert "Page too big to fit" not in text
