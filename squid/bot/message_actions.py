"""**Squid actions**, a message menu listing what the reader can do with that message.

discord.py allows five message menus, so a feature adds its action here instead of taking a
slot: its cog implements `MessageActionSource`, next to the code that checks and runs the action.
"""

from collections.abc import Sequence
from typing import TYPE_CHECKING, Protocol, Self, override, runtime_checkable

import discord
from discord import app_commands

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.frame import ScreenFrame
from squid.bot.routes import AppRequest
from squid.bot.ui import text_node
from squid.core.i18n import tr
from squid_ui.ext.discord import Cog, Request, ResponseSpec, Screen
from squid_ui.ext.discord.commands import to_locale_str
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    import squid.bot.app

type MessageAction = ui.semantic.Action[Request]


@runtime_checkable
class MessageActionSource(Protocol):
    """A cog with something to offer on messages."""

    async def message_actions(self, request: AppRequest, message: discord.Message) -> Sequence[MessageAction]:
        """Return what the caller can do with a server message, or nothing.

        Offer an action only when it would work now, and check permission again when it is pressed.
        """
        ...


class MessageActionsScreen(Screen[None]):
    """The actions every loaded cog offers on one message."""

    policy = ResponseSpec(audience="personal", timeout=600)

    def __init__(self, actions: Sequence[MessageAction]) -> None:
        self._actions = actions

    @classmethod
    async def load(cls, request: AppRequest, message: discord.Message) -> Self:
        """Ask the cogs in the order they were loaded."""
        sources = [cog for cog in request.client.cogs.values() if isinstance(cog, MessageActionSource)]
        return cls([action for source in sources for action in await source.message_actions(request, message)])

    @override
    def render(self) -> ui.LayoutNode[ComponentsV2Target, Request]:
        if not self._actions:
            return text_node(
                tr(
                    t"message-actions-none = There's nothing you can do with this message. "
                    t"Try a poll, a build post or a starboard message."
                )
            )
        return ScreenFrame(title=tr(t"message-actions-title = Squid actions"), body=(), actions=self._actions)


class MessageActionsCog[BotT: squid.bot.app.RedstoneSquid](Cog[BotT]):
    """Own the **Squid actions** message menu."""

    @sd.context_menu(
        name=to_locale_str(tr(t"command-message-actions = Squid actions")),
        defer="private",
        allowed_contexts=app_commands.AppCommandContext(guild=True),
    )
    async def open(self, request: Request[Self, BotT], message: discord.Message) -> MessageActionsScreen:
        """List what the caller can do with the right-clicked message."""
        return await MessageActionsScreen.load(request, message)


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    await bot.add_cog(MessageActionsCog(bot))
