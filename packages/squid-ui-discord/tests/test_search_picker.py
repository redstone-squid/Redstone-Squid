"""SearchPicker query loading, paging, and selection through a Discord message root.

The stale-completion test drives the resource loader directly to control the order
in which two queries finish.
"""

from dataclasses import dataclass

import anyio
import discord

import squid_ui as sl
import squid_ui_widgets as sp
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.testing import commit_render, interaction_harness, query
from squid_ui.selectors import select as select_node
from squid_ui.testing import submit_event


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
) -> sp.SearchPicker[Entry]:
    async def committed(_event: sl.ActionEvent, values: tuple[Entry, ...]) -> None:
        commits.append(values)

    return sp.SearchPicker(
        lambda query: sl.sources.list_source(tuple(item for item in items if query.lower() in item.label.lower())),
        identity=lambda item: item.key,
        label=lambda item: item.label,
        description=lambda item: f"ID {item.key}",
        picked=picked,
        minimum=minimum,
        maximum=maximum,
        on_pick=committed,
        pagination=sl.pages.auto(size=2),
    )


async def _search(message_root: MessageRoot, lookup: sp.SearchPicker[Entry], query: str) -> None:
    spec = sl.forms.FormSpec("Search", (sl.forms.TextField(key="query", label="Search"),))
    await message_root.dispatch_submit(
        "lookup.search",
        interaction_harness(),
        spec,
        {"query": query},
        lookup._searched,
    )


async def test_lookup_searches_picks_resolved_items_and_removes_them() -> None:
    commits: list[tuple[Entry, ...]] = []
    lookup = _lookup((Entry("a", "Alpha"), Entry("b", "Beta")), commits)
    message_root = MessageRoot(lookup, access=Everyone(), timeout=None)

    await _search(message_root, lookup, "a")

    assert lookup.session is not None and lookup.session.snapshot is not None
    commit_render(message_root)
    await message_root.dispatch("lookup.results", interaction_harness(), ["a"])
    assert lookup.picked == (Entry("a", "Alpha"),)
    assert commits == [(Entry("a", "Alpha"),)]

    commit_render(message_root)
    await message_root.dispatch("lookup.remove.a", interaction_harness())
    assert lookup.picked == ()
    assert commits[-1] == ()


async def test_single_lookup_replaces_and_minimum_gates_removal() -> None:
    commits: list[tuple[Entry, ...]] = []
    first = Entry("a", "Alpha")
    lookup = _lookup((first, Entry("b", "Beta")), commits, picked=(first,), minimum=1, maximum=1)
    message_root = MessageRoot(lookup, access=Everyone(), timeout=None)

    await _search(message_root, lookup, "Beta")
    commit_render(message_root)
    await message_root.dispatch("lookup.results", interaction_harness(), ["b"])

    assert lookup.picked == (Entry("b", "Beta"),)
    assert commits == [(Entry("b", "Beta"),)]
    rendered = commit_render(message_root)
    remove = query(rendered, select_node(discord.ui.Button).label("Remove")).one().node
    assert remove.disabled


async def test_lookup_picks_several_results_in_one_callback() -> None:
    commits: list[tuple[Entry, ...]] = []
    items = (Entry("a", "Alpha"), Entry("b", "Beta"), Entry("c", "Gamma"))
    lookup = _lookup(items, commits, maximum=3)
    message_root = MessageRoot(lookup, access=Everyone(), timeout=None)

    await _search(message_root, lookup, "a")
    rendered = commit_render(message_root)
    assert query(rendered, select_node(discord.ui.Select)).one().node.max_values == 2
    await message_root.dispatch("lookup.results", interaction_harness(), ["a", "b"])
    assert commits == [items[:2]]

    commit_render(message_root)
    await message_root.dispatch("lookup.next", interaction_harness())
    commit_render(message_root)
    await message_root.dispatch("lookup.results", interaction_harness(), ["c"])
    assert commits == [items[:2], items]


async def test_lookup_pages_with_the_query_source_and_renders_no_results() -> None:
    commits: list[tuple[Entry, ...]] = []
    lookup = _lookup((Entry("a", "Alpha"), Entry("b", "Beta"), Entry("c", "Gamma")), commits)
    message_root = MessageRoot(lookup, access=Everyone(), timeout=None)

    await _search(message_root, lookup, "")
    assert lookup.query is None

    await _search(message_root, lookup, "a")
    commit_render(message_root)
    await message_root.dispatch("lookup.next", interaction_harness())
    assert lookup.session is not None and lookup.session.snapshot is not None
    assert lookup.session.snapshot.loaded.batch.items == (Entry("c", "Gamma"),)

    await _search(message_root, lookup, "missing")
    assert "No results" in str(commit_render(message_root).to_components())


async def test_lookup_drops_a_stale_query_completion() -> None:
    entered = {query: anyio.Event() for query in ("old", "new")}
    release = {query: anyio.Event() for query in ("old", "new")}
    new_settled = anyio.Event()

    class DelayedSource:
        capabilities = sl.sources.SourceCapabilities(
            backward=True,
            offsets=True,
            jumpable=True,
            count=sl.sources.CountPrecision.EXACT,
        )

        def __init__(self, query: str) -> None:
            self.query = query

        async def fetch(self, position: sl.sources.Position, fetch_size: int) -> sl.sources.Batch[Entry]:
            entered[self.query].set()
            await release[self.query].wait()
            return sl.sources.Batch(
                position,
                (Entry(self.query, self.query),),
                item_count=1,
            )

    async def committed(_event: sl.ActionEvent, _picked: tuple[Entry, ...]) -> None:
        pass

    lookup = sp.SearchPicker(
        DelayedSource,
        identity=lambda item: item.key,
        label=lambda item: item.label,
        on_pick=committed,
    )

    async def settle_new() -> None:
        assert lookup.session is not None and lookup.session.operation is not None
        await lookup.session.operation
        new_settled.set()

    await lookup._searched(submit_event({"query": "old"}))
    async with anyio.create_task_group() as tasks:
        assert lookup.session is not None and lookup.session.operation is not None
        tasks.start_soon(lookup.session.operation.resolve)
        await entered["old"].wait()
        await lookup._searched(submit_event({"query": "new"}))
        tasks.start_soon(settle_new)
        await entered["new"].wait()
        release["new"].set()
        await new_settled.wait()
        release["old"].set()

    assert lookup.session is not None and lookup.session.snapshot is not None
    assert lookup.query == "new"
    assert lookup.session.snapshot.loaded.batch.items == (Entry("new", "new"),)
