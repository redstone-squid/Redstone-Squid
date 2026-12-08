"""Experimental reactive rendering for a native discord.py view."""

import asyncio

import anyio

import discord
from squid_reactivity import Reactive, Subscriptions, observe_reads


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
        if self._mounted or self.is_finished() or self.is_dispatching():
            msg = "mount requires a fresh view"
            raise RuntimeError(msg)
        self._mounted = True
        dirty = asyncio.Event()
        subscriptions = Subscriptions(lambda _: dirty.set())

        def content() -> str:
            dirty.clear()
            with observe_reads() as reads:
                result = self.render()
            subscriptions.stage(reads.addresses())
            subscriptions.commit()
            return result

        async def refresh() -> None:
            while True:
                await dirty.wait()
                if self.is_finished():
                    return
                await interaction.edit_original_response(content=content(), view=self)

        try:
            await interaction.response.send_message(content(), view=self, ephemeral=ephemeral)
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(refresh)
                await self.wait()
                tasks.cancel_scope.cancel()
        finally:
            subscriptions.close()
            self.stop()
