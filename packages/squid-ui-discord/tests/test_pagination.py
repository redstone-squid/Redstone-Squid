"""Engine pagination tests."""

from dataclasses import KW_ONLY, replace
from typing import override

import discord
import pytest
from discord.state import ConnectionState
from discord.ui.view import ViewStore

import squid_ui as ui
from squid_ui import Component, field, fields, paragraph, section
from squid_ui.ext.discord import Everyone, MessageRoot, live
from squid_ui.ext.discord.limits import LIMITS
from squid_ui.ext.discord.planning import components_v2_target
from squid_ui.ext.discord.primitives import Code, Heading, Lines
from squid_ui.ext.discord.runtime import DiscordUIRuntime
from squid_ui.ext.discord.target_types import ComponentsV2Target, DiscordAdapter
from squid_ui.ext.discord.testing import commit_render, interaction_harness, press_label
from squid_ui.planning import plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.target import AdapterProfile
from squid_ui.target_types import Axis
from tests.support.planning import retained_allocation


class Browser(Component[ComponentsV2Target]):
    @override
    def render(self):
        return [Heading("Entries"), Lines(("first", "second", "third", "fourth")).paged(key="entries", page_size=1)]


class TwoBrowsers(Component[ComponentsV2Target]):
    @override
    def setup(self) -> None:
        self.left_version = "old"

    @override
    def render(self):
        left = tuple(f"{self.left_version} left {index}" for index in range(3))
        right = tuple(f"right {index}" for index in range(3))
        return [
            Lines(left).paged(key="left", page_size=1),
            Lines(right).paged(key="right", page_size=1),
        ]


class ControlledLog(Component[ComponentsV2Target]):
    """Keeps its own page, as a filtered list does so a new filter can return to page one."""

    _: KW_ONLY
    initial_page: int = 0
    accept: bool = True

    page: int = ui.state(0)

    @override
    def setup(self) -> None:
        self.page = self.initial_page
        self.turns: list[int] = []

    async def _turn(self, event: ui.PageEvent) -> None:
        self.turns.append(event.page)
        if self.accept:
            self.page = event.page

    @override
    def render(self):
        entries = tuple(f"entry {index}" for index in range(3))
        return [Lines(entries).paged(key="log", page_size=1, page=self.page, on_change=self._turn)]


class TestControlledPagination:
    def _labels(self, view) -> list[str]:
        return [child.label or "" for child in view.walk_children() if isinstance(child, discord.ui.Button)]

    async def test_a_turn_reaches_the_application(self):
        log = ControlledLog(initial_page=2)
        message_root = MessageRoot(log, access=Everyone(), timeout=None)
        commit_render(message_root)
        interaction = interaction_harness()

        await press_label(message_root, "Previous", interaction)

        assert log.turns == [1]
        edited = interaction.response.edit_message.await_args.kwargs["view"]
        assert any("2 / 3" in text for text in self._labels(edited))


class TestMountPagination:
    def _nav_buttons(self, view) -> list[discord.ui.Button]:
        return [item for item in view.walk_children() if isinstance(item, discord.ui.Button)]

    async def test_next_advances_and_edges_disable(self):
        message_root = MessageRoot(Browser(), access=Everyone(), timeout=None)
        commit_render(message_root)
        interaction = interaction_harness()

        await press_label(message_root, "Next", interaction)

        edited = interaction.response.edit_message.await_args.kwargs["view"]
        prev_button, indicator, _ = self._nav_buttons(edited)
        assert not prev_button.disabled
        assert indicator.label == "2 / 4"

    async def test_next_keeps_its_id_and_route_across_draws(self, monkeypatch):
        root = MessageRoot(Browser(), access=Everyone(), timeout=None)
        store = ViewStore(object.__new__(ConnectionState))
        tasks = []
        monkeypatch.setattr(store, "add_task", tasks.append)
        store.add_view(commit_render(root), 42)

        async def click(label):
            [view] = store._synced_message_views.values()
            custom_id = next(button.custom_id for button in self._nav_buttons(view) if button.label == label)
            assert custom_id is not None
            interaction = interaction_harness(message_id=42)
            interaction.type = discord.InteractionType.component
            interaction.data = {"custom_id": custom_id, "component_type": 2}
            sent = interaction.response.edit_message.callback

            async def edit(*args, **kwargs):
                # discord.py files the new view as the edit is sent, before the root
                # stops the view it replaces.
                store.add_view(kwargs["view"], 42)
                return await sent(*args, **kwargs)

            interaction.response.edit_message.callback = edit
            store.dispatch_view(2, custom_id, interaction)
            await DiscordUIRuntime.dispatch_unmatched_control(interaction)
            assert not interaction.response.is_done(), "the press fell through to the unmatched fallback"
            await tasks.pop()
            return custom_id

        first = await click("Next")
        assert await click("Next") == first
        assert root.presentation.cursor("entries").position.page == 2
        await click("Previous")
        assert root.presentation.cursor("entries").position.page == 1

    async def test_press_on_a_replaced_draw_rebases(self):
        root = MessageRoot(Browser(), access=Everyone(), timeout=None)
        view = commit_render(root)
        live.track(root)
        next_id = next(button.custom_id for button in self._nav_buttons(view) if button.label == "Next")
        await press_label(root, "Next", interaction_harness())

        # No registered view matches, as when the press beat the redraw's registration.
        for _ in range(5):
            interaction = interaction_harness()
            interaction.type = discord.InteractionType.component
            interaction.data = {"custom_id": next_id, "component_type": 2}
            await DiscordUIRuntime.dispatch_unmatched_control(interaction)
            assert interaction.response.is_done()
        assert root.presentation.cursor("entries").position.page == 3

    async def test_two_pagers_advance_independently(self):
        message_root = MessageRoot(TwoBrowsers(), access=Everyone(), timeout=None)
        commit_render(message_root)

        await message_root.dispatch("left.next", interaction_harness())

        assert {key: cursor.position.page for key, cursor in message_root.presentation.cursors.items()} == {
            "left": 1,
            "right": 0,
        }


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("x" * 320, id="unbroken"),
        pytest.param("a long line of words " * 13, id="word-breaks"),
        pytest.param("水🚪" * 110, id="unicode"),
        pytest.param("code with ``` and `\n" * 15, id="fences-and-line-breaks"),
    ],
)
def test_paginated_documents_fit_on_every_page(body: str) -> None:
    budget = 160
    card_node = section(paragraph("intro").truncate(), fields(field("k", "v")), title=ui.heading("Title"))
    result = plan(
        ui.stack(card_node, Code(body).paged(key="code")),
        target=components_v2_target(
            AdapterProfile(DiscordAdapter, "pagination-tests", "1"), limits=replace(LIMITS, total_text=budget)
        ),
    )
    assert result.certificate is CertificateScope.FAMILY
    ((occurrence, region),) = retained_allocation(result).regions.items()
    assert len(region.cuts) > 1
    for page in range(len(region.cuts)):
        selected = result.for_page({occurrence: page})
        assert selected.cost.get(Axis.DISPLAY_TEXT) <= budget
