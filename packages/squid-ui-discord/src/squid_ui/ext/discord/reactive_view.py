"""Experimental reactive rendering for a native discord.py view."""

import asyncio
from contextlib import ExitStack

import anyio

import discord
from squid_reactivity import Reactive, observe_reads
from squid_reactivity.subscriptions import Subscriptions


class ReactiveView(discord.ui.View, Reactive):
    """Render a classic Discord message from tracked state and native items."""

    _mounted: bool = False

    def render(self) -> str:
        """Update native items and return message content."""
        raise NotImplementedError

    async def mount(self, interaction: discord.Interaction, *, ephemeral: bool = False) -> None:
        """Send the initial interaction response and refresh it until the view finishes.

        Await this in the command. Button callbacks own their interaction responses.
        Cancellation or a delivery failure stops the view and releases subscriptions.
        """
        await _mount(self, interaction, ephemeral)


class ReactiveLayoutView(discord.ui.LayoutView, Reactive):
    """Render a Components V2 message using native layout items."""

    _mounted: bool = False

    def render(self) -> None:
        """Update the view's items from tracked state."""
        raise NotImplementedError

    async def mount(self, interaction: discord.Interaction, *, ephemeral: bool = False) -> None:
        """Send the layout and refresh it until the view finishes."""
        await _mount(self, interaction, ephemeral)


async def _mount(view: ReactiveView | ReactiveLayoutView, interaction: discord.Interaction, ephemeral: bool) -> None:
    if view._mounted or view.is_finished() or view.is_dispatching():
        msg = "Use a fresh view that has never been mounted or dispatched"
        raise RuntimeError(msg)
    view._mounted = True
    dirty = asyncio.Event()
    subscriptions = Subscriptions(lambda _: dirty.set())

    def content() -> str | None:
        dirty.clear()
        with observe_reads() as reads:
            result = view.render()
        subscriptions.stage(reads.addresses())
        subscriptions.commit()
        return result

    async def refresh() -> None:
        while True:
            await dirty.wait()
            if view.is_finished():
                return
            text = content()
            if isinstance(view, ReactiveLayoutView):
                await interaction.edit_original_response(view=view)
            else:
                await interaction.edit_original_response(content=text, view=view)

    with ExitStack() as cleanup:
        cleanup.callback(view.stop)
        cleanup.callback(subscriptions.close)
        text = content()
        if isinstance(view, ReactiveLayoutView):
            await interaction.response.send_message(view=view, ephemeral=ephemeral)
        else:
            await interaction.response.send_message(text, view=view, ephemeral=ephemeral)
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(refresh)
            await view.wait()
            tasks.cancel_scope.cancel()
