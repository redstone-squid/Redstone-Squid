"""Minecraft version announcements from the tracker channel."""

from typing import TYPE_CHECKING

import discord

from squid.bot.i18n import localization_for, resolve_locale
from squid.bot.ui import render_payload, text_node
from squid.core.actors import ActingContext
from squid.core.versions.errors import InvalidVersionError
from squid_i18n import md_tr
from squid_ui.content.text import localization_scope
from squid_ui.ext.discord import Cog
from squid_ui.ext.discord.delivery import send_to

if TYPE_CHECKING:
    import squid.bot.app


class VersionTracker[BotT: squid.bot.app.RedstoneSquid](Cog[BotT], name="VersionTracker"):
    """Ingest version announcements from the configured tracker channel."""

    @Cog.listener(name="on_message")
    async def on_message_version_add(self, message: discord.Message) -> None:
        """Ingest version announcements, ignoring our own replies and non-version posts."""
        if message.guild is None or message.guild.id != self.bot.owner_server_id:
            return
        settings = await self.bot.current_application().settings.get_runtime()
        channel_id = message.channel.id
        if channel_id != settings.version_tracker_channel_id:
            return
        if message.author == self.bot.user:
            return
        try:
            headline = message.content.split("\n", 1)[0].rstrip()
            suffix = " [breaking]"
            announcer = self.bot.open(ActingContext.worker("discord.version-announcement"))
            version = await announcer.versions.add(
                headline.removesuffix(suffix), breaks_compatibility=headline.endswith(suffix)
            )
        except InvalidVersionError:
            return
        locale = await resolve_locale(message, self.bot)
        with localization_scope(localization_for(locale)):
            payload = render_payload(
                [
                    text_node(
                        md_tr(
                            t"bot-version-tracking-version-added-successfully = Version added successfully: {version}",
                        )
                    )
                ]
            )
        await send_to(self.bot.get_channel(channel_id))(  # type: ignore[arg-type]
            payload
        )


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    """Load the version tracker cog."""
    await bot.add_cog(VersionTracker(bot))
