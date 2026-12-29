"""Resource-backed master-detail browsing."""

from dataclasses import dataclass
from typing import override

import discord
import pytest

import squid_ui as ui
import squid_ui.ext.html
import squid_ui_widgets as widgets
from squid_ui import testing as engine
from squid_ui.ext.discord.testing import StagedUI, commit_render, stage
from squid_ui.selectors import select


@dataclass(frozen=True, slots=True)
class Entry:
    key: str
    label: str


def _menu(staged: StagedUI) -> discord.ui.Select:
    return staged.query(select(discord.ui.Select)).one().node


async def test_custom_layout_can_leave_the_detail_without_returning_to_the_list() -> None:
    exits: list[str] = []

    async def leave(_event: ui.ActionEvent) -> None:
        exits.append("left")

    browser = widgets.Browser(
        (Entry("a", "A"), Entry("b", "B"), Entry("c", "C")),
        identity=lambda item: item.key,
        label=lambda item: item.label,
        detail=lambda item: item.label,
        pagination=ui.pages.auto(size=3),
        layout=lambda view: (
            view.render()
            if view.opened is None
            else (
                *view.detail(),
                ui.action_row(*view.steps(), ui.action("Leave", ui.command(leave), key="browser.back")),
            )
        ),
    )
    await engine.choose(browser, "browser.open", "a")
    await browser.detail_content.resolve()

    first = engine.render_tree(browser)
    step = engine.find(first, ui.semantic.Action, key="browser.item-next")
    await step.on_trigger(engine.press_event())
    await step.on_trigger(engine.press_event())
    await browser.detail_content.resolve()
    await engine.press(browser, "browser.back")

    assert exits == ["left"]
    assert browser.opened == Entry("b", "B")


async def test_stepping_between_items_follows_the_list_order_in_time() -> None:
    browser = widgets.Browser(
        (Entry("a", "A"), Entry("b", "B")),
        identity=lambda item: item.key,
        label=lambda item: item.label,
        detail=lambda item: item.label,
        chronology=ui.sources.Chronology.OLDEST_FIRST,
    )
    await engine.choose(browser, "browser.open", "a")
    await browser.detail_content.resolve()
    tree = engine.render_tree(browser)

    assert engine.labels(engine.find(tree, ui.semantic.Action, key="browser.item-previous")) == ["Older"]
    assert engine.labels(engine.find(tree, ui.semantic.Action, key="browser.item-next")) == ["Newer"]


async def test_live_rows_built_on_every_read_still_open() -> None:
    class Row:
        def __init__(self, key: str) -> None:
            self.key = key

    class Library(ui.Component):
        @ui.resource
        async def keys(self) -> tuple[str, ...]:
            return ("a", "b")

        def __init__(self) -> None:
            self.browser = widgets.Browser(
                lambda: tuple(map(Row, self.keys.latest_value)),
                identity=lambda row: row.key,
                label=lambda row: row.key,
                detail=lambda row: f"Opened {row.key}",
            )

        @override
        def render(self) -> ui.LayoutNode:
            return self.keys.render(lambda _: self.browser)

    async with stage(Library()) as staged:
        await staged.select(["b"])
        assert staged.has_text("Opened b")


async def test_search_picker_accumulates_selections_across_menu_windows() -> None:
    source = ui.sources.ListSource(tuple(str(index) for index in range(90)), fixed_groups=True)
    picks: list[tuple[str, ...]] = []

    async def picked(_event: ui.ActionEvent, items: tuple[str, ...]) -> None:
        picks.append(items)

    picker = widgets.SearchPicker(
        lambda _query: source, identity=str, label=str, maximum=40, on_pick=picked, pagination=ui.pages.auto(size=60)
    )
    async with stage(picker) as staged:
        form = await staged.press("Search", expect="form")
        await form.submit({"query": "entries"})
        assert _menu(staged).max_values == 25
        await staged.select(["0", "24"])
        await staged.press(selector='Button[label="Next"]')
        await staged.press(selector='Button[label="Next"]')
        assert _menu(staged).max_values == 10
        await staged.select(["59"])
        assert picks == [("0", "24"), ("0", "24", "59")]
        await staged.press("Next")
        assert _menu(staged).options[0].value == "60"
        await staged.press("Previous")
        assert _menu(staged).options[0].value == "50"
        assert picker.session is not None
        picker.session.reveal("26")
        commit_render(staged.root)
        assert _menu(staged).options[0].value == "25"
        await staged.press("Previous")
        assert _menu(staged).options[0].value == "0"


async def test_grid_and_picker_share_ordered_picks_and_swap_without_a_partial_commit() -> None:
    changes: list[tuple[str, ...]] = []

    async def picked(_event: ui.ActionEvent, entries: tuple[str, ...]) -> None:
        changes.append(entries)

    picker = widgets.SearchPicker(
        ui.sources.ListSource,
        identity=str,
        label=str,
        minimum=2,
        maximum=2,
        on_pick=picked,
    )
    revision = 1
    grid = picker.selection.controls(("a", "b"), revision=lambda: revision)
    await grid.toggle("a")(engine.press_event())
    await grid.change(engine.choice_event("b", "a"))
    await grid.remove("a")(engine.press_event())

    window = picker.selection.controls(("c", "d"), revision=lambda: revision)
    await window.replace("a")(engine.choice_event("d"))
    revision += 1
    await window.replace("b")(engine.choice_event("c"))
    assert picker.picked == ("d", "b")
    assert changes == [("a",), ("a", "b"), ("d", "b")]


@pytest.mark.parametrize("maximum", [25, 40])
async def test_every_picked_result_can_be_removed_after_a_full_menu_submission(maximum: int) -> None:
    entries = tuple(str(i) for i in range(60))
    source = ui.sources.ListSource(entries)

    async def picked(_event: ui.ActionEvent, _entries: tuple[str, ...]) -> None: ...

    picker = widgets.SearchPicker(
        lambda _query: source,
        identity=str,
        label=str,
        maximum=maximum,
        on_pick=picked,
        pagination=ui.pages.auto(size=60),
    )
    async with stage(picker) as staged:
        form = await staged.press("Search", expect="form")
        await form.submit({"query": "entries"})
        await staged.select(entries[:25])
        assert picker.picked == entries[:25]
        if maximum == 25:
            assert "lookup.results" not in staged.root.snapshot().handler_keys
        else:
            assert _menu(staged).max_values == maximum - 25

        seen: set[str] = set()
        while True:
            controls = {control.key or "": control for control in staged.controls()}
            window = {key.removeprefix("lookup.remove.") for key in controls if key.startswith("lookup.remove.")}
            assert window - seen
            seen.update(window)
            if "24" in window:
                break
            await staged.press(
                next(controls[key] for key in controls if "__cursor_next." in key and "lookup.picked" in key)
            )
        assert seen == set(entries[:25])
        await staged.press(controls["lookup.remove.24"])
        assert picker.picked == entries[:24]
        assert _menu(staged).max_values == maximum - 24


@pytest.mark.parametrize("event_last", [False, True])
async def test_last_reveal_wins_across_event_and_navigator(event_last: bool) -> None:
    async def reveal(event: ui.PressEvent) -> None:
        if event_last:
            browser.session.reveal("29")
        event.reveal(browser.rows, "0")
        if not event_last:
            browser.session.reveal("29")

    browser = widgets.Browser(
        tuple(map(str, range(30))),
        identity=str,
        label=str,
        detail=str,
        pagination=ui.pages.numbered(size=30),
        layout=lambda view: ui.stack(
            ui.actions(ui.action("Reveal", reveal, key="reveal"), key="extra", overflow="menu"),
            view.render(),
        ),
    )
    async with stage(browser) as staged:
        for _ in range(2):
            await staged.press("Reveal")
            assert browser.session.displayed.part == (0 if event_last else 1)
            assert not staged.root.presentation.pending_reveals
            await staged.root.refresh()
            assert browser.session.displayed.part == (0 if event_last else 1)
            await staged.press("Next" if event_last else "Previous")
