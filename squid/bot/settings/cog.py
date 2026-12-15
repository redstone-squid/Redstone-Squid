"""Personal and server settings commands."""

from typing import TYPE_CHECKING, Self

from discord import app_commands

import squid_ui.ext.discord as sd
from squid.bot.settings.personal import PersonalSettings, open_server_settings
from squid.bot.settings.screen import SettingsPanel
from squid.bot.utils.permissions import hide_unless
from squid_i18n import tr
from squid_ui.ext.discord import Cog, Request

if TYPE_CHECKING:
    import squid.bot.app


class SettingsCog[BotT: squid.bot.app.RedstoneSquid](Cog[BotT], name="Settings"):
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=tr(t"command-settings-name = settings"),
        description=tr(t"command-settings-help = Choose your language, catalogue titles, and notifications"),
        defer="private",
    )
    async def settings(self, request: Request[Self, BotT]) -> PersonalSettings:
        return await PersonalSettings.open(request)

    @sd.command(
        name=tr(t"command-server-settings-name = server-settings"),
        description=tr(t"command-server-settings-help = Configure this server"),
        defer="private",
    )
    @app_commands.guild_only()
    @hide_unless(manage_guild=True)
    async def server_settings(self, request: Request[Self, BotT]) -> SettingsPanel:
        return await open_server_settings(request)


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    await bot.add_cog(SettingsCog(bot))
    bot.ui_router.mount(__name__, PersonalSettings.open, open_server_settings)


async def teardown(bot: squid.bot.app.RedstoneSquid) -> None:
    bot.ui_router.unmount(__name__)
