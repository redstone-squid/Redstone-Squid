"""Development-only wiring for the Squid Layouts diagnostics cog."""

import discord

import squid.bot.app
import squid_ui.ext.discord as sd


async def _authorized(bot: squid.bot.app.RedstoneSquid, user: discord.abc.User) -> bool:
    """Keep runtime internals behind both development mode and bot ownership."""
    return bot.development_mode and await bot.is_owner(user)


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    """Add the package-owned devtools with this process's policy and session manager."""
    await bot.add_cog(
        sd.devtools.DevTools(
            bot,
            check=_authorized,
            manager=bot.sessions,
            scheduler=bot.ui.scheduler,
            action_ledger=bot.action_ledger,
        )
    )
