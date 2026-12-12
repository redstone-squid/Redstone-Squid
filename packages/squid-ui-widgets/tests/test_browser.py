"""Resource-backed master-detail browsing."""

from dataclasses import dataclass
from typing import override

import discord
import pytest

import squid_ui as sl
import squid_ui.ext.html
import squid_ui_widgets as sp
from squid_reactivity import Reactive, computed
from squid_ui import testing as engine
from squid_ui.chrome import DEFAULT_CHROME
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import commit_render, stage
from squid_ui_widgets._source_page import source_navigation_state


@dataclass(frozen=True, slots=True)
class Entry:
    key: str
    label: str


async def _loaded(
    items: tuple[Entry, ...], *, extent: int = 2, fixed_groups: bool = False
) -> tuple[sl.sources.BatchSource[Entry], sl.sources.LoadedBatch[Entry]]:
    source = sl.sources.list_source(items, fixed_groups=fixed_groups)
    loaded = await sl.sources.BatchLoader(source, extent, lambda item: item.key).load()
    assert loaded is not None
    return source, loaded


async def test_opening_builds_one_detail_component_per_entry_and_back_closes_it() -> None:
    source, loaded = await _loaded((Entry("a", "A"), Entry("b", "B")))
    built: list[str] = []

    class Detail(sl.Component[ComponentsV2Target]):
        def __init__(self, entry: Entry) -> None:
            self.entry = entry

        @override
        def render(self) -> sl.LayoutNode:
            return sl.paragraph(self.entry.label)

    def detail(entry: Entry) -> Detail:
        built.append(entry.key)
        return Detail(entry)

    browser = sp.Browser(
        source,
        identity=lambda item: item.key,
        label=lambda item: item.label,
        detail=detail,
        pagination=sl.pages.auto(size=2),
    )
    browser.session.replace(loaded)

    async with stage(browser) as ui:
        await ui.select("browser.open", ["a"])
        assert browser.opened == Entry("a", "A")
        assert built == ["a"], "one detail per open, not one per render"
        await ui.root.refresh()
        await ui.press("browser.item-next")
        assert browser.opened == Entry("b", "B")
        assert built == ["a", "b"]
        await ui.press("browser.back")
        assert browser.opened is None
        assert not ui.root.presentation.pending_reveals


async def test_on_back_replaces_returning_to_the_list() -> None:
    source, loaded = await _loaded((Entry("a", "A"), Entry("b", "B")))
    exits: list[str] = []

    async def leave(_event: sl.ActionEvent) -> None:
        exits.append("left")

    browser = sp.Browser(
        source,
        identity=lambda item: item.key,
        label=lambda item: item.label,
        detail=lambda item: item.label,
        pagination=sl.pages.auto(size=2),
        on_back=leave,
    )
    browser.session.replace(loaded)
    await engine.choose(browser, "browser.open", "a")
    await browser.detail_content.resolve()

    await engine.press(browser, "browser.back")

    assert exits == ["left"]
    assert browser.opened == Entry("a", "A")


async def test_navigating_keeps_the_previous_window_visible_while_the_next_is_pending() -> None:
    """Retain the loaded page until its replacement is ready."""
    source, loaded = await _loaded((Entry("a", "A"), Entry("b", "B"), Entry("c", "C")), fixed_groups=True)
    browser = sp.Browser(
        source,
        identity=lambda item: item.key,
        label=lambda item: item.label,
        detail=lambda item: item.label,
        pagination=sl.pages.numbered(size=2, adjustable=True),
    )
    browser.session.replace(loaded)

    def controls(view: discord.ui.LayoutView) -> list[list[tuple[str, bool]]]:
        return [
            [
                (item.label or "", item.disabled)
                if isinstance(item, discord.ui.Button)
                else (", ".join(option.label for option in item.options), item.disabled)
                for item in row.children
                if isinstance(item, discord.ui.Button | discord.ui.Select)
            ]
            for row in view.walk_children()
            if isinstance(row, discord.ui.ActionRow)
        ]

    async with stage(browser, nav=sl.nav.jump) as ui:
        before = controls(commit_render(ui.root))
        browser.session.move("next", revision=browser.session.revision)

        assert browser.session.busy
        assert browser.session.snapshot is not None and browser.session.snapshot.loaded == loaded
        assert "Loading" not in "\n".join(engine.texts(engine.render_tree(browser)))
        pending = controls(commit_render(ui.root))
        assert pending == before
        assert sum(map(len, pending)) == 4  # picker, previous, position, next

        assert browser.session.operation is not None
        await browser.session.operation
        ready = controls(commit_render(ui.root))
        assert [("C", False)] in ready
        assert [disabled for _, disabled in next(row for row in ready if len(row) == 3)] == [False, False, True]


async def test_the_overview_hook_receives_the_loaded_window() -> None:
    source, loaded = await _loaded((Entry("a", "A"),))
    seen: list[sl.sources.LoadedBatch[Entry]] = []
    browser = sp.Browser(
        source,
        identity=lambda item: item.key,
        label=lambda item: item.label,
        detail=lambda item: item.label,
        overview=lambda current: (seen.append(current), sl.note("Warning"))[1],
    )
    browser.session.replace(loaded)

    nodes = engine.render_tree(browser)

    assert nodes
    assert seen == [loaded]
    assert "Warning" in engine.texts(nodes)


def _paged_browser(
    source: sl.sources.BatchSource[Entry], chronology: sl.sources.Chronology | None = None
) -> sp.Browser[Entry]:
    return sp.Browser(
        source,
        identity=lambda item: item.key,
        label=lambda item: item.label,
        detail=lambda item: item.label,
        pagination=sl.pages.auto(size=2),
        chronology=chronology,
    )


async def test_paging_says_previous_and_next_unless_the_list_is_sorted_by_time() -> None:
    source, loaded = await _loaded((Entry("a", "A"), Entry("b", "B"), Entry("c", "C")))
    plain = _paged_browser(source)
    plain.session.replace(loaded)
    newest_first = _paged_browser(source, sl.sources.Chronology.NEWEST_FIRST)
    newest_first.session.replace(loaded)

    async with stage(plain) as ui:
        assert ui.control("browser.next").payload["label"] == "Next"
    async with stage(newest_first) as ui:
        assert ui.control("browser.next").payload["label"] == "Older"


async def test_stepping_between_items_follows_the_list_order_in_time() -> None:
    source, loaded = await _loaded((Entry("a", "A"), Entry("b", "B")))
    browser = _paged_browser(source, sl.sources.Chronology.OLDEST_FIRST)
    browser.session.replace(loaded)

    await engine.choose(browser, "browser.open", "a")
    await browser.detail_content.resolve()
    tree = engine.render_tree(browser)

    assert engine.labels(engine.find(tree, sl.semantic.Action, key="browser.item-previous")) == ["Older"]
    assert engine.labels(engine.find(tree, sl.semantic.Action, key="browser.item-next")) == ["Newer"]


async def test_a_single_item_has_no_step_buttons() -> None:
    source, loaded = await _loaded((Entry("a", "A"),))
    browser = _paged_browser(source)
    browser.session.replace(loaded)

    await engine.choose(browser, "browser.open", "a")
    await browser.detail_content.resolve()

    tree = engine.render_tree(browser)
    assert not {"browser.item-previous", "browser.item-next"} & set(engine.keys(tree))
    assert "browser.back" in engine.keys(tree)


async def test_page_numbers_appear_only_when_there_is_more_than_one_page() -> None:
    one_page_source, one_page = await _loaded((Entry("a", "A"), Entry("b", "B")))
    single = _paged_browser(one_page_source)
    single.session.replace(one_page)
    two_page_source, two_pages = await _loaded((Entry("a", "A"), Entry("b", "B"), Entry("c", "C")), fixed_groups=True)
    paged = _paged_browser(two_page_source)
    paged.session.replace(two_pages)

    assert not [text for text in engine.texts(engine.render_tree(single)) if "of 1" in text]
    async with stage(paged) as ui:
        assert ui.control("browser.seek.jump").payload["label"] == "1 / 2"


async def test_source_count_is_not_a_layout_page_count() -> None:
    source = sl.sources.list_source(tuple(str(i) for i in range(23)))
    loaded = await sl.sources.BatchLoader(source, 10, str).load()
    assert loaded is not None
    facts = source_navigation_state(loaded, source.capabilities, key="results", fetch_size=10, chrome=DEFAULT_CHROME)
    assert facts is not None
    assert facts.extent is None and facts.index is None
    assert facts.total == 23 and facts.visible_range == (1, 10)

    fixed = sl.sources.list_source(tuple(str(i) for i in range(23)), fixed_groups=True)
    loaded = await sl.sources.BatchLoader(fixed, 10, str).load()
    assert loaded is not None
    facts = source_navigation_state(loaded, fixed.capabilities, key="results", fetch_size=10, chrome=DEFAULT_CHROME)
    assert facts is not None
    assert facts.extent == 3 and facts.index == 0
    assert facts.unit.value == "groups"


async def test_large_batch_pages_its_rows_and_picker_without_fetching_again() -> None:
    items = tuple(f"entry-{index:02}" for index in range(60))
    sizes: list[int] = []

    class Source:
        capabilities = sl.sources.SourceCapabilities()

        async def fetch(self, position: sl.sources.Position, fetch_size: int) -> sl.sources.Batch[str]:
            sizes.append(fetch_size)
            return sl.sources.Batch(position, items[:fetch_size])

    browser = sp.Browser(
        Source(), identity=str, label=str, detail=lambda key: f"Detail {key}", pagination=sl.pages.auto(size=60)
    )
    async with stage(browser) as ui:
        for start in range(0, 60, 25):
            if start:
                await ui.press(selector='Button[label="Next"]')
            options = ui.control("browser.open").payload["options"]
            visible = tuple(option["value"] for option in options)
            assert visible == items[start : start + 25]
            text = "\n".join(ui.texts())
            assert tuple(key for key in items if key in text) == visible
        await ui.select("browser.open", ["entry-50"])
        await ui.press("browser.item-previous")
        assert "Detail entry-49" in ui.texts()
        await ui.press("browser.back")
        assert "entry-49" in "\n".join(ui.texts())
        assert ui.control("browser.open").payload["options"][-1]["value"] == "entry-49"
        assert sizes == [60]

        planned = sl.planning.plan(engine.render_tree(browser), target=squid_ui.ext.html.target())
        rendered = squid_ui.ext.html.Renderer().draw(planned.scene, plan=planned)
        assert rendered.count("<option") == 60
        assert 'data-squid-action="browser.open"' in rendered


async def test_search_picker_accumulates_selections_across_menu_windows() -> None:
    source = sl.sources.list_source(tuple(str(index) for index in range(90)), fixed_groups=True)
    picks: list[tuple[str, ...]] = []

    async def picked(_event: sl.ActionEvent, items: tuple[str, ...]) -> None:
        picks.append(items)

    picker = sp.SearchPicker(
        lambda _query: source, identity=str, label=str, maximum=40, on_pick=picked, pagination=sl.pages.auto(size=60)
    )
    async with stage(picker) as ui:
        form = await ui.press("lookup.search", expect="form")
        await form.submit({"query": "entries"})
        assert ui.control("lookup.results").payload["max_values"] == 25
        await ui.select("lookup.results", ["0", "24"])
        await ui.press(selector='Button[label="Next"]')
        await ui.press(selector='Button[label="Next"]')
        assert ui.control("lookup.results").payload["max_values"] == 10
        await ui.select("lookup.results", ["59"])
        assert picks == [("0", "24"), ("0", "24", "59")]
        await ui.press("lookup.next")
        assert ui.control("lookup.results").payload["options"][0]["value"] == "60"
        await ui.press("lookup.previous")
        assert ui.control("lookup.results").payload["options"][0]["value"] == "50"
        assert picker.session is not None
        picker.session.reveal("26")
        commit_render(ui.root)
        assert ui.control("lookup.results").payload["options"][0]["value"] == "25"
        await ui.press("lookup.previous")
        assert ui.control("lookup.results").payload["options"][0]["value"] == "0"


async def test_long_summaries_can_page_within_a_menu_window() -> None:
    browser = sp.Browser(
        sl.sources.list_source(tuple(str(index) for index in range(26))),
        identity=str,
        label=str,
        summary=lambda item: f"Summary {item}: " + "content " * 45,
        detail=str,
        pagination=sl.pages.auto(size=26),
    )
    async with stage(browser) as ui:
        seen: list[str] = []
        while len(seen) < 26:
            options = tuple(option["value"] for option in ui.control("browser.open").payload["options"])
            text = "\n".join(ui.texts())
            assert options == tuple(str(i) for i in range(26) if f"Summary {i}:" in text)
            seen.extend(options)
            if len(seen) < 26:
                await ui.press(selector='Button[label="Next"]')
        assert seen == [str(i) for i in range(26)]
        await ui.select("browser.open", ["25"])
        await ui.press("browser.back")
        assert "Summary 25:" in "\n".join(ui.texts())


@pytest.mark.parametrize("maximum", [25, 40])
async def test_every_picked_result_can_be_removed_after_a_full_menu_submission(maximum: int) -> None:
    entries = tuple(str(i) for i in range(60))
    source = sl.sources.list_source(entries)

    async def picked(_event: sl.ActionEvent, _entries: tuple[str, ...]) -> None: ...

    picker = sp.SearchPicker(
        lambda _query: source,
        identity=str,
        label=str,
        maximum=maximum,
        on_pick=picked,
        pagination=sl.pages.auto(size=60),
    )
    async with stage(picker) as ui:
        form = await ui.press("lookup.search", expect="form")
        await form.submit({"query": "entries"})
        await ui.select("lookup.results", entries[:25])
        assert picker.picked == entries[:25]
        if maximum == 25:
            assert "lookup.results" not in ui.root.snapshot().handler_keys
        else:
            assert ui.control("lookup.results").payload["max_values"] == maximum - 25

        seen: set[str] = set()
        while True:
            keys = ui.root.snapshot().handler_keys
            window = {key.removeprefix("lookup.remove.") for key in keys if key.startswith("lookup.remove.")}
            assert window - seen
            seen.update(window)
            if "24" in window:
                break
            await ui.press(next(key for key in keys if key.startswith("__cursor_next.") and "lookup.picked" in key))
        assert seen == set(entries[:25])
        await ui.press("lookup.remove.24")
        assert picker.picked == entries[:24]
        assert ui.control("lookup.results").payload["max_values"] == maximum - 24


async def test_navigation_follows_parts_and_reveals_unloaded_rows() -> None:
    browser = sp.Browser(
        tuple(map(str, range(90))),
        identity=str,
        label=str,
        detail=str,
        pagination=sl.pages.numbered(size=30, adjustable=True),
    )
    async with stage(browser) as ui:

        def first() -> str:
            return ui.control("browser.open").payload["options"][0]["value"]

        assert first() == "0"
        await ui.press("browser.next")
        assert first() == "25"
        await ui.press("browser.next")
        assert first() == "30"
        await ui.press("browser.previous")
        assert first() == "25"
        browser.session.reveal("89")
        assert browser.session.operation is not None
        await browser.session.operation
        commit_render(ui.root)
        assert first() == "85"


async def test_custom_controls_override_the_host_for_this_browser() -> None:
    def compact(controls: sl.nav.Controls) -> sl.semantic.ActionRow:
        return sl.action_row(controls.previous("Back"), controls.jump(), controls.next("More"))

    browser = sp.Browser(
        ("a", "b", "c"), identity=str, label=str, detail=str, pagination=sl.pages.auto(size=1, controls=compact)
    )
    async with stage(browser, nav=sl.nav.steps) as ui:
        assert ui.control("browser.next").label == "More"
        await ui.press("browser.next")
        assert ui.control("browser.seek.jump").label == "2 / 3"


async def test_descendant_reveals_a_different_page_through_the_nearest_navigator() -> None:
    class Detail(sl.Component[ComponentsV2Target]):
        @override
        def render(self) -> sl.LayoutNode:
            navigator = self.inject(sl.nav.current)

            async def show(_event: sl.PressEvent) -> None:
                navigator.reveal("c")

            return sl.action_row(sl.action("Show C", show, key="show-c"))

    browser = sp.Browser(
        ("a", "b", "c"), identity=str, label=str, detail=lambda _: Detail(), pagination=sl.pages.numbered(size=2)
    )
    async with stage(browser) as ui:
        await ui.select("browser.open", ["a"])
        await ui.press("show-c")
        assert ui.control("browser.open").payload["options"][0]["value"] == "c"
        assert browser.session.page == 2


async def test_delivery_invalidates_readers_of_split_navigation_only_when_position_changes() -> None:
    browser = sp.Browser(
        tuple(map(str, range(30))), identity=str, label=str, detail=str, pagination=sl.pages.numbered(size=30)
    )
    assert browser.session.operation is not None
    await browser.session.operation
    reads: list[bool] = []

    class Reader(Reactive):
        @computed
        def can_next(self) -> bool:
            reads.append(browser.session.can_next)
            return reads[-1]

    reader = Reader()
    assert not reader.can_next
    async with stage(browser) as ui:
        assert reader.can_next
        await ui.root.refresh()
        assert reader.can_next
        assert reads == [False, True]
        await ui.press("browser.next")
        assert not reader.can_next
        assert browser.session.can_previous


@pytest.mark.parametrize("event_last", [False, True])
async def test_last_reveal_wins_across_event_and_navigator(event_last: bool) -> None:
    async def reveal(event: sl.PressEvent) -> None:
        if event_last:
            browser.session.reveal("29")
        event.reveal(sl.element_ref(sl.semantic.ListItem, "0"))
        if not event_last:
            browser.session.reveal("29")

    browser = sp.Browser(
        tuple(map(str, range(30))),
        identity=str,
        label=str,
        detail=str,
        pagination=sl.pages.numbered(size=30),
        overview=lambda _: sl.actions(sl.action("Reveal", reveal, key="reveal"), key="extra", overflow="menu"),
    )
    async with stage(browser) as ui:
        for _ in range(2):
            await ui.press("reveal")
            assert browser.session.displayed.part == (0 if event_last else 1)
            assert not ui.root.presentation.pending_reveals
            await ui.root.refresh()
            assert browser.session.displayed.part == (0 if event_last else 1)
            await ui.press("browser.next" if event_last else "browser.previous")


async def test_custom_seek_accepts_the_same_page_number_as_the_navigator() -> None:
    seen: list[sl.nav.Controls] = []

    def controls(context: sl.nav.Controls) -> sl.semantic.ActionRow:
        seen.append(context)
        return sl.action_row(context.previous(), context.jump(), context.next())

    browser = sp.Browser(
        ("a", "b", "c"), identity=str, label=str, detail=str, pagination=sl.pages.numbered(size=1, controls=controls)
    )
    async with stage(browser):
        seek = seen[-1].on_seek
        assert callable(seek)
        await seek(engine.press_event(), 2)
        assert browser.session.operation is not None
        await browser.session.operation
        assert browser.session.page == 2


async def test_delivered_event_supersedes_a_pending_remote_reveal() -> None:
    browser = sp.Browser(
        tuple(map(str, range(60))), identity=str, label=str, detail=str, pagination=sl.pages.numbered(size=30)
    )
    async with stage(browser) as ui:
        session = browser.session
        session.reveal("59")
        pending = session.operation
        assert pending is not None
        scope = ui.root.runtime.placements.for_key("browser.open")
        assert scope is not None
        ui.root.presentation.request_reveal(scope, sl.element_ref(sl.semantic.ListItem, "29"))
        commit_render(ui.root)
        assert session.displayed.part == 1
        await pending
        assert session.operation is None
        assert session.page == 1
        assert session.displayed.part == 1


@pytest.mark.parametrize(
    ("fixed", "policy", "footer"),
    [
        (True, sl.pages.windows(size=2, footer=True), "1\N{EN DASH}2 of 3"),
        (False, sl.pages.numbered(size=2, footer=True), "Page 1 of 2"),
    ],
)
async def test_footer_follows_the_selected_pagination_mode(
    fixed: bool, policy: sl.pages.Pagination, footer: str
) -> None:
    source, loaded = await _loaded((Entry("a", "A"), Entry("b", "B"), Entry("c", "C")), fixed_groups=fixed)
    browser = sp.Browser(
        source,
        identity=lambda item: item.key,
        label=lambda item: item.label,
        detail=lambda item: item.label,
        pagination=policy,
    )
    browser.session.replace(loaded)

    assert footer in engine.texts(engine.render_tree(browser))
