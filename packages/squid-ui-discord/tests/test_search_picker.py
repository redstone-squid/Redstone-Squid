"""SearchPicker query loading, paging, and selection through a Discord message root.

The stale-completion test drives the resource loader directly to control the order
in which two queries finish.
"""

from dataclasses import dataclass

import anyio
import discord

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.testing import (
    commit_render,
    interaction_harness,
    iter_component_payloads,
    press_label,
    query,
    stage,
)
from squid_ui.selectors import select as select_node
from squid_ui.testing import submit


@dataclass(frozen=True, slots=True)
class Entry:
    key: str
    label: str


def _lookup(
    items: tuple[Entry, ...],
    commits: list[tuple[Entry, ...]],
    *,
    picked: tuple[Entry, ...] = (),
    minimum: int = 0,
    maximum: int = 2,
) -> widgets.SearchPicker[Entry]:
    async def committed(_event: ui.ActionEvent, values: tuple[Entry, ...]) -> None:
        commits.append(values)

    return widgets.SearchPicker(
        lambda query: ui.sources.ListSource(tuple(item for item in items if query.lower() in item.label.lower())),
        identity=lambda item: item.key,
        label=lambda item: item.label,
        description=lambda item: f"ID {item.key}",
        picked=picked,
        minimum=minimum,
        maximum=maximum,
        on_pick=committed,
        pagination=ui.pages.auto(size=2),
    )


async def test_lookup_searches_picks_resolved_items_and_removes_them() -> None:
    commits: list[tuple[Entry, ...]] = []
    lookup = _lookup((Entry("a", "Alpha"), Entry("b", "Beta")), commits)
    message_root = MessageRoot(lookup, access=Everyone(), timeout=None)

    await submit(lookup, "lookup.search", {"query": "a"})

    assert lookup.session is not None and lookup.session.snapshot is not None
    commit_render(message_root)
    await message_root.dispatch("lookup.results", interaction_harness(), ["a"])
    assert lookup.picked == (Entry("a", "Alpha"),)
    assert commits == [(Entry("a", "Alpha"),)]

    commit_render(message_root)
    await press_label(message_root, "Remove", interaction_harness())
    assert lookup.picked == ()
    assert commits[-1] == ()


async def test_single_lookup_replaces_and_minimum_gates_removal() -> None:
    commits: list[tuple[Entry, ...]] = []
    first = Entry("a", "Alpha")
    lookup = _lookup((first, Entry("b", "Beta")), commits, picked=(first,), minimum=1, maximum=1)
    message_root = MessageRoot(lookup, access=Everyone(), timeout=None)

    await submit(lookup, "lookup.search", {"query": "Beta"})
    commit_render(message_root)
    await message_root.dispatch("lookup.results", interaction_harness(), ["b"])

    assert lookup.picked == (Entry("b", "Beta"),)
    assert commits == [(Entry("b", "Beta"),)]
    rendered = commit_render(message_root)
    assert not query(rendered, select_node(discord.ui.Button).label("Remove")).all()


async def test_lookup_picks_several_results_in_one_callback() -> None:
    commits: list[tuple[Entry, ...]] = []
    items = (Entry("a", "Alpha"), Entry("b", "Beta"), Entry("c", "Gamma"))
    lookup = _lookup(items, commits, maximum=3)
    message_root = MessageRoot(lookup, access=Everyone(), timeout=None)

    await submit(lookup, "lookup.search", {"query": "a"})
    rendered = commit_render(message_root)
    assert query(rendered, select_node(discord.ui.Select)).one().node.max_values == 2
    await message_root.dispatch("lookup.results", interaction_harness(), ["a", "b"])
    assert commits == [items[:2]]

    commit_render(message_root)
    await press_label(message_root, "Next", interaction_harness())
    commit_render(message_root)
    await message_root.dispatch("lookup.results", interaction_harness(), ["c"])
    assert commits == [items[:2], items]


async def test_lookup_pages_with_the_query_source_and_renders_no_results() -> None:
    commits: list[tuple[Entry, ...]] = []
    lookup = _lookup((Entry("a", "Alpha"), Entry("b", "Beta"), Entry("c", "Gamma")), commits)
    async with stage(lookup) as staged:
        await (await staged.press("Search", expect="form")).submit({"query": "a"})
        await staged.press("Next")
        assert lookup.session is not None and lookup.session.snapshot is not None
        assert lookup.session.snapshot.loaded.batch.items == (Entry("c", "Gamma"),)
        # Paged results put Search in the navigation row rather than a row of its own.
        search, previous = staged.control("Search"), staged.control("Previous")
        rows = [row for row in iter_component_payloads(staged._view().to_components()) if row.get("type") == 1]
        assert any(
            {search.custom_id, previous.custom_id} <= {child.get("custom_id") for child in row["components"]}
            for row in rows
        )

        await (await staged.press(search, expect="form")).submit({"query": "missing"})
        assert staged.has_text("No results")


async def test_lookup_drops_a_stale_query_completion() -> None:
    entered = {query: anyio.Event() for query in ("old", "new")}
    release = {query: anyio.Event() for query in ("old", "new")}
    new_settled = anyio.Event()

    class DelayedSource:
        capabilities = ui.sources.SourceCapabilities(
            backward=True,
            offsets=True,
            jumpable=True,
            count=ui.sources.CountPrecision.EXACT,
        )

        def __init__(self, query: str) -> None:
            self.query = query

        async def fetch(self, position: ui.sources.Position, fetch_size: int) -> ui.sources.Batch[Entry]:
            entered[self.query].set()
            await release[self.query].wait()
            return ui.sources.Batch(
                position,
                (Entry(self.query, self.query),),
                item_count=1,
            )

    async def committed(_event: ui.ActionEvent, _picked: tuple[Entry, ...]) -> None:
        pass

    lookup = widgets.SearchPicker(
        DelayedSource,
        identity=lambda item: item.key,
        label=lambda item: item.label,
        on_pick=committed,
    )

    async def settle_new() -> None:
        assert lookup.session is not None and lookup.session.operation is not None
        await lookup.session.operation
        new_settled.set()

    await submit(lookup, "lookup.search", {"query": "old"})
    async with anyio.create_task_group() as tasks:
        assert lookup.session is not None and lookup.session.operation is not None
        tasks.start_soon(lookup.session.operation.resolve)
        await entered["old"].wait()
        await submit(lookup, "lookup.search", {"query": "new"})
        tasks.start_soon(settle_new)
        await entered["new"].wait()
        release["new"].set()
        await new_settled.wait()
        release["old"].set()

    assert lookup.session is not None and lookup.session.snapshot is not None
    assert lookup.query == "new"
    assert lookup.session.snapshot.loaded.batch.items == (Entry("new", "new"),)
