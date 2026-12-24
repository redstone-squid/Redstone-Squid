"""Relay select welcome messages to a general discussion channel."""

import logging
from random import random
from typing import TYPE_CHECKING

import discord
from discord import AllowedMentions
from discord.ext.commands import Cog

from squid.bot._types import GuildMessageable
from squid.bot.ui import render_payload, text_node
from squid.core.i18n import tr
from squid_i18n import Text, mention
from squid_ui.ext.discord.delivery import send_to

if TYPE_CHECKING:
    import squid.bot.app

logger = logging.getLogger(__name__)


class WelcomeRelay[BotT: squid.bot.app.RedstoneSquid](Cog):
    """Listens for built-in welcome messages and occasionally mirrors them elsewhere."""

    def __init__(self, bot: BotT):
        self.bot = bot

    @Cog.listener(name="on_message")
    async def maybe_forward_welcome_message(self, message: discord.Message):
        """Forward some welcome system messages to the general channel."""
        if message.type is not discord.MessageType.new_member:
            return
        settings = await self.bot.current_application().settings.get_runtime()
        if (
            not settings.welcome_enabled
            or message.channel.id != settings.welcome_channel_id
            or random() >= settings.welcome_forward_chance
        ):
            return
        general_channel = await self.bot.get_or_fetch_messageable_channel(settings.welcome_relay_channel_id)
        if not isinstance(general_channel, GuildMessageable):
            logger.warning("General channel %s is not messageable", settings.welcome_relay_channel_id)
            return

        # Text keeps the mention structured; a "<@id>" string would be escaped as literal text.
        member = mention(message.author.id)
        parts = message.system_content.split(message.author.name)
        # A username like "you" can also occur in Discord's greeting.
        content = Text.join(member, parts) if len(parts) == 2 else tr(t"welcome-relay-greeting = Welcome, {member}!")
        await send_to(
            general_channel,
            allowed_mentions=AllowedMentions(users=False, roles=False, everyone=False, replied_user=False),
        )(render_payload([text_node(content)]))


async def setup(bot: squid.bot.app.RedstoneSquid):
    """Called by discord.py when the cog is added to the bot via bot.load_extension."""
    await bot.add_cog(WelcomeRelay(bot))
