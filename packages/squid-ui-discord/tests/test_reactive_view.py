import asyncio
from unittest.mock import AsyncMock

import anyio
import discord

from squid_reactivity import state
from squid_ui.ext.discord.reactive_view import ReactiveView


class Counter(ReactiveView):
    count: int = state(0)

    def render(self) -> str:
        return str(self.count)

    @discord.ui.button(label="Add")
    async def add(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        self.count += 1


async def test_native_callback_and_external_write_during_edit() -> None:
    view = Counter()
    opened = asyncio.Event()
    editing = asyncio.Event()
    release = asyncio.Event()
    delivered = asyncio.Event()
    edits: list[str] = []

    async def edit(*, content: str, view: ReactiveView) -> None:
        edits.append(content)
        editing.set()
        await release.wait()
        if content == "2":
            delivered.set()

    command = AsyncMock()
    command.response.send_message.side_effect = lambda *args, **kwargs: opened.set()
    command.edit_original_response.side_effect = edit
    press = AsyncMock()
    with anyio.fail_after(3):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(view.mount, command)
            await opened.wait()
            button = view.children[0]
            assert isinstance(button, discord.ui.Button)
            await button.callback(press)
            await editing.wait()
            view.count += 1
            release.set()
            await delivered.wait()
            view.stop()

    command.response.send_message.assert_awaited_once_with("0", view=view, ephemeral=False)
    press.response.defer.assert_awaited_once()
    assert edits == ["1", "2"]
