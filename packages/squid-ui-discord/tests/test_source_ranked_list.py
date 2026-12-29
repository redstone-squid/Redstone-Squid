"""SourceRankedList loading and paging through a Discord message root.

These integration tests inspect loading presentations, followup edits, and retained rows
after failure. The message root drives the resource and makes those delivery effects observable.
"""

from dataclasses import dataclass
from typing import override

import discord
import pytest

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui.ext.discord import Everyone, MessageRoot, testing
from squid_ui.ext.discord.primitives import Button, Row
from squid_ui.ext.discord.testing import delivered_to, interaction_harness, message_harness, press_label
from squid_ui.planning.pagination.navigation import NavigationContext, page_jump_nav, page_select_nav
from squid_ui.sources import Batch, Position


def _texts(view: discord.ui.View | discord.ui.LayoutView) -> list[str]:
    return testing.payload_texts(view)


def _page_control(root: MessageRoot, name: str) -> str:
    return next(key for key in root.snapshot().handler_keys if key.endswith(f".{name}"))


def _labels(view: discord.ui.View | discord.ui.LayoutView) -> list[str]:
    return testing.payload_labels(view)


@dataclass(frozen=True)
class Score:
    name: str
    points: int


class ScoreSource:
    def __init__(
        self,
        entries: tuple[tuple[str, int], ...],
        *,
        capabilities: ui.sources.SourceCapabilities,
    ) -> None:
        self.entries = entries
        self.capabilities = capabilities
        self.requests: list[Position] = []

    async def fetch(self, position: Position, fetch_size: int) -> Batch[widgets.RankedEntry | tuple[str, int]]:
        self.requests.append(position)
        keys = tuple(label for label, _score in self.entries)
        if position.anchor in keys:
            anchor = keys.index(position.anchor)
            if position.direction is ui.sources.Direction.FORWARD:
                offset = anchor + 1
            elif position.direction is ui.sources.Direction.BACKWARD:
                offset = max(0, anchor - fetch_size)
            else:
                offset = anchor
        else:
            offset = position.offset
        visible = self.entries[offset : offset + fetch_size]
        total = len(self.entries) if self.capabilities.count is not ui.sources.CountPrecision.NONE else None
        resolved_anchor = visible[0][0] if visible else None
        return Batch(
            Position(resolved_anchor, offset),
            visible,
            previous=Position(resolved_anchor, max(0, offset - fetch_size), ui.sources.Direction.BACKWARD)
            if offset > 0 and self.capabilities.backward
            else None,
            next=Position(visible[-1][0], offset + len(visible), ui.sources.Direction.FORWARD)
            if offset + fetch_size < len(self.entries)
            else None,
            item_count=total,
        )


class FlakyScoreSource(ScoreSource):
    def __init__(self, entries: tuple[tuple[str, int], ...], *, capabilities: ui.sources.SourceCapabilities) -> None:
        super().__init__(entries, capabilities=capabilities)
        self.fail_next = False

    @override
    async def fetch(self, position: Position, fetch_size: int) -> Batch[widgets.RankedEntry | tuple[str, int]]:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("source unavailable")
        return await super().fetch(position, fetch_size)


@pytest.mark.parametrize(
    ("capabilities", "expected"),
    [
        (
            ui.sources.SourceCapabilities(
                offsets=True, jumpable=True, count=ui.sources.CountPrecision.EXACT, fixed_groups=True
            ),
            "-# Page 1 of 2",
        ),
        (
            ui.sources.SourceCapabilities(offsets=True, jumpable=True, count=ui.sources.CountPrecision.EXACT),
            "-# 1\N{EN DASH}2 of 3",
        ),
        (ui.sources.SourceCapabilities(offsets=True, count=ui.sources.CountPrecision.EXACT), "-# 1\N{EN DASH}2 of 3"),
        (
            ui.sources.SourceCapabilities(offsets=True, count=ui.sources.CountPrecision.APPROXIMATE),
            "-# 1\N{EN DASH}2 of \\~3",
        ),
        (ui.sources.SourceCapabilities(offsets=True), "-# 1\N{EN DASH}2"),
        (ui.sources.SourceCapabilities(), None),
    ],
)
async def test_source_ranked_list_gates_numeric_chrome_by_capability(
    capabilities: ui.sources.SourceCapabilities, expected: str | None
) -> None:
    source = ScoreSource(
        (("Ada", 30), ("Grace", 20), ("Edsger", 10)),
        capabilities=capabilities,
    )
    ranked = widgets.SourceRankedList(
        source, key="leaderboard", identity=lambda entry: entry[0], pagination=ui.pages.auto(size=2, footer=True)
    )
    message_root = MessageRoot(ranked, access=Everyone(), timeout=None)

    await message_root.send(delivered_to(message_harness()))

    assert message_root._presenter.publication.view is not None
    numeric = [text for text in _texts(message_root._presenter.publication.view) if text.startswith("-#")]
    assert numeric == ([] if expected is None else [expected])


async def test_source_ranked_list_shows_progress_and_follows_source_navigation() -> None:
    source = ScoreSource(
        (("Ada", 30), ("Grace", 20), ("Edsger", 10), ("Barbara", 5), ("Donald", 1)),
        capabilities=ui.sources.SourceCapabilities(
            backward=False,
            offsets=True,
            jumpable=True,
            count=ui.sources.CountPrecision.EXACT,
            fixed_groups=True,
        ),
    )
    ranked = widgets.SourceRankedList(
        source, key="stream", identity=lambda entry: entry[0], pagination=ui.pages.auto(size=2)
    )
    message_root = MessageRoot(ranked, access=Everyone(), timeout=None)
    await message_root.send(delivered_to(message_harness()))

    assert message_root._presenter.publication.view is not None
    # A ranking is not ordered by time, so the step is "Next", not "Newer".
    assert _labels(message_root._presenter.publication.view) == ["1 / 3", "Next"]
    interaction = interaction_harness()
    await press_label(message_root, "Next", interaction)

    pending = interaction.response.edit_message.await_args.kwargs["view"]
    assert "-# Loading…" in _texts(pending)
    edited = interaction.followup.edit_message.await_args.kwargs["view"]
    assert "-# Loading…" not in _texts(edited)
    assert source.requests[-1] == Position("Grace", 2, ui.sources.Direction.FORWARD)
    assert "3. **Edsger** — 10\n4. **Barbara** — 5" in _texts(edited)
    assert "2 / 3" in _labels(edited)


async def test_source_ranked_list_retains_stale_rows_and_retries_the_failed_request() -> None:
    source = FlakyScoreSource(
        (("Ada", 30), ("Grace", 20), ("Edsger", 10), ("Barbara", 5)),
        capabilities=ui.sources.SourceCapabilities(
            backward=True,
            offsets=True,
            jumpable=True,
            count=ui.sources.CountPrecision.EXACT,
        ),
    )
    message_root = MessageRoot(
        widgets.SourceRankedList(
            source, key="stream", identity=lambda entry: entry[0], pagination=ui.pages.auto(size=2)
        ),
        access=Everyone(),
        timeout=None,
    )
    await message_root.send(delivered_to(message_harness()))

    source.fail_next = True
    failed_interaction = interaction_harness()
    await press_label(message_root, "Next", failed_interaction)

    failed = failed_interaction.followup.edit_message.await_args.kwargs["view"]
    assert "1. **Ada** — 30\n2. **Grace** — 20" in _texts(failed)
    assert "-# Could not load entries." in _texts(failed)
    assert "Retry" in _labels(failed)

    retry_interaction = interaction_harness()
    await press_label(message_root, "Retry", retry_interaction)

    pending = retry_interaction.response.edit_message.await_args.kwargs["view"]
    assert "-# Loading…" in _texts(pending)
    settled = retry_interaction.followup.edit_message.await_args.kwargs["view"]
    assert source.requests[-1] == Position("Grace", 2, ui.sources.Direction.FORWARD)
    assert "3. **Edsger** — 10\n4. **Barbara** — 5" in _texts(settled)


async def test_a_jumpable_source_seeks_by_page() -> None:
    source = ScoreSource(
        (("Ada", 30), ("Grace", 20), ("Edsger", 10), ("Barbara", 5), ("Donald", 1)),
        capabilities=ui.sources.SourceCapabilities(
            offsets=True, jumpable=True, count=ui.sources.CountPrecision.EXACT, fixed_groups=True
        ),
    )
    message_root = MessageRoot(
        widgets.SourceRankedList(
            source, key="stream", identity=lambda entry: entry[0], pagination=ui.pages.auto(size=2)
        ),
        access=Everyone(),
        timeout=None,
        nav=page_select_nav,
    )
    await message_root.send(delivered_to(message_harness()))

    interaction = interaction_harness()
    await message_root.dispatch(_page_control(message_root, "seek"), interaction, ["2"])

    # Page 2 of a page_size=2 source is item offset 4, not item offset 2.
    assert source.requests[-1] == Position(offset=4)
    pending = interaction.response.edit_message.await_args.kwargs["view"]
    assert "-# Loading…" in _texts(pending)
    edited = interaction.followup.edit_message.await_args.kwargs["view"]
    assert "-# Loading…" not in _texts(edited)
    assert "5. **Donald** — 1" in _texts(edited)


async def test_a_sequential_source_offers_no_jump_control() -> None:
    source = ScoreSource(
        (("Ada", 30), ("Grace", 20), ("Edsger", 10)),
        capabilities=ui.sources.SourceCapabilities(offsets=True, count=ui.sources.CountPrecision.EXACT),
    )
    seen: list[NavigationContext] = []

    def nav(context):
        seen.append(context)
        return page_select_nav(context)

    message_root = MessageRoot(
        widgets.SourceRankedList(
            source, key="stream", identity=lambda entry: entry[0], pagination=ui.pages.auto(size=2)
        ),
        access=Everyone(),
        timeout=None,
        nav=nav,
    )
    await message_root.send(delivered_to(message_harness()))

    assert seen[-1].on_seek is None
    assert message_root._presenter.publication.view is not None
    assert not [
        item for item in message_root._presenter.publication.view.walk_children() if isinstance(item, discord.ui.Select)
    ]


async def test_source_ranked_list_uses_the_message_root_navigation_factory() -> None:
    source = ScoreSource(
        (("Ada", 30), ("Grace", 20), ("Edsger", 10)),
        capabilities=ui.sources.SourceCapabilities(offsets=True, count=ui.sources.CountPrecision.EXACT),
    )
    seen = []

    def nav(context):
        seen.append(context.state)
        return (Row((Button("More", context.on_next, "more"),)),)

    message_root = MessageRoot(
        widgets.SourceRankedList(
            source, key="leaderboard", identity=lambda entry: entry[0], pagination=ui.pages.auto(size=2)
        ),
        access=Everyone(),
        timeout=None,
        nav=nav,
    )
    await message_root.send(delivered_to(message_harness()))

    assert seen[-1].visible_range == (1, 2)
    assert seen[-1].total == 3
    assert message_root._presenter.publication.view is not None and _labels(
        message_root._presenter.publication.view
    ) == ["More"]


async def test_page_form_jumps_to_a_source_offset_beyond_25_pages() -> None:
    source = ScoreSource(
        tuple((f"Player {index}", index) for index in range(200)),
        capabilities=ui.sources.SourceCapabilities(
            offsets=True, jumpable=True, count=ui.sources.CountPrecision.EXACT, fixed_groups=True
        ),
    )
    ranked = widgets.SourceRankedList(
        source, key="ranked", identity=lambda entry: entry[0], pagination=ui.pages.auto(size=2)
    )
    root = MessageRoot(ranked, access=Everyone(), timeout=None, nav=page_jump_nav)
    await root.send(delivered_to(message_harness()))
    for number in (73, 100, 1):
        interaction = interaction_harness()
        await root.dispatch(_page_control(root, "jump"), interaction)
        modal = interaction.response.send_modal.await_args.args[0]
        modal.children[0].component._value = str(number)
        await modal.on_submit(interaction_harness())
        assert source.requests[-1].offset == (number - 1) * 2
        assert ranked.session.snapshot is not None
        assert ranked.session.snapshot.loaded.batch.position.offset == (number - 1) * 2


@pytest.mark.parametrize("show_fetch_size", [False, True])
async def test_optional_fetch_size_form_can_shrink_a_single_page(show_fetch_size: bool) -> None:
    ranked = widgets.SourceRankedList(
        ui.sources.ListSource(("a", "b", "c")),
        key="ranked",
        identity=str,
        label=str,
        value=str,
        pagination=ui.pages.auto(size=3, adjustable=show_fetch_size),
    )
    root = MessageRoot(ranked, access=Everyone(), timeout=None)
    await root.send(delivered_to(message_harness()))
    assert root._presenter.publication.view is not None
    assert ("Items per page" in _labels(root._presenter.publication.view)) is show_fetch_size
    if not show_fetch_size:
        return
    interaction = interaction_harness()
    await press_label(root, "Items per page", interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    assert modal.children[0].component.default == "3"
    modal.children[0].component._value = "1"
    await modal.on_submit(interaction_harness())
    assert ranked.page_size == 1
    assert ranked.session.snapshot is not None
    assert ranked.session.snapshot.loaded.batch.items == ("a",)
    await press_label(root, "Next", interaction_harness())
    assert ranked.session.snapshot.loaded.batch.items == ("b",)
