"""Page-number forms use the latest pager without bypassing normal dispatch."""

from dataclasses import KW_ONLY
from typing import override

import discord
import pytest

import squid_ui as ui
from squid_ui.ext.discord import DISCORD_V1_DPY27, DISCORD_V2_DPY27, Everyone, MessageRoot, Owner
from squid_ui.ext.discord.primitives import Lines, Text
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.ext.discord.testing import commit_classic_render, commit_render, interaction_harness
from squid_ui.planning.pagination.navigation import page_jump_nav


class JumpPages(ui.Component[DiscordTarget]):
    _: KW_ONLY
    controlled: bool = False
    count: int = ui.state(12)
    visible: bool = ui.state(True)
    page: int = ui.state(0)

    @override
    def setup(self) -> None:
        self.turns: list[int] = []

    async def turn(self, event: ui.PageEvent) -> None:
        self.turns.append(event.page)
        self.page = event.page

    @override
    def render(self):
        if not self.visible:
            return Text("No results")
        return Lines(tuple(f"Entry {index}" for index in range(self.count))).paged(
            key="entries",
            page_size=1,
            page=self.page if self.controlled else 0,
            on_change=self.turn if self.controlled else None,
        )


async def open_jump(root: MessageRoot, key: str = "entries.jump") -> discord.ui.Modal:
    interaction = interaction_harness(components_v2=root.target != DISCORD_V1_DPY27)
    await root.dispatch(key, interaction)
    return interaction.response.send_modal.await_args.args[0]


def page_input(modal: discord.ui.Modal) -> discord.ui.TextInput:
    label = modal.children[0]
    assert isinstance(label, discord.ui.Label)
    field = label.component
    assert isinstance(field, discord.ui.TextInput)
    return field


@pytest.mark.parametrize("target", [DISCORD_V1_DPY27, DISCORD_V2_DPY27])
@pytest.mark.parametrize("controlled", [False, True])
async def test_jump_opens_and_updates_any_page(target, controlled: bool) -> None:
    component = JumpPages(controlled=controlled)
    root = MessageRoot(component, access=Everyone(), timeout=None, nav=page_jump_nav, target=target)
    if target == DISCORD_V1_DPY27:
        commit_classic_render(root)
    else:
        commit_render(root)
    for number in (11, 12, 1, 1):
        modal = await open_jump(root)
        field = page_input(modal)
        assert field.default is not None
        assert (
            int(field.default)
            == (component.page if controlled else root.presentation.cursor("entries").position.page) + 1
        )
        field._value = str(number)
        submitted = interaction_harness(components_v2=target != DISCORD_V1_DPY27)
        await modal.on_submit(submitted)
        if controlled:
            assert component.page == number - 1
            assert component.turns[-1] == number - 1
        else:
            assert root.presentation.cursor("entries").position.page == number - 1
        assert submitted.response.is_done()


async def test_submission_still_checks_access() -> None:
    root = MessageRoot(JumpPages(), access=Everyone(), timeout=None, nav=page_jump_nav)
    commit_render(root)
    modal = await open_jump(root)
    root.access = Owner(999999)
    page_input(modal)._value = "11"
    await modal.on_submit(interaction_harness())
    assert root.presentation.cursor("entries").position.page == 0
