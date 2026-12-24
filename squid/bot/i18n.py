"""Discord-facing locale resolution and translation helpers."""

import logging
from typing import TYPE_CHECKING, Any, cast, override

import anyio
import discord
from discord import app_commands
from discord.ext import commands

from squid.bot.actors import user_install_only
from squid.bot.chrome import CHROME
from squid.core.actors import ActingContext, UserActor, current_acting_context
from squid.core.i18n import DEFAULT_LOCALE, localization_for, negotiate_locale, preload_localizations
from squid_i18n import Localization, Text, localization_scope
from squid_ui.ext.discord.commands import to_locale_str as to_locale_str
from squid_ui.ext.discord.contracts import RequestSource
from squid_ui.ext.discord.request import Request
from squid_ui.ext.discord.runtime import DiscordUIRuntime

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

logger = logging.getLogger(__name__)

INTERACTION_LOCALE_BUDGET_SECONDS = 1.0
"""How long an interaction waits for the guild's override. Nothing is acknowledged until it has a locale."""


async def resolve_locale(
    target: discord.Interaction[Any] | commands.Context[Any] | discord.Message,
    client: RedstoneSquid,
) -> str:
    """Resolve the locale to respond in for an interaction, command, or message.

    Fallback chain: per-guild admin override (`server_settings.locale`) ->
    the guild's Discord-reported locale -> the invoking user's Discord
    client locale (interactions only) -> `DEFAULT_LOCALE`. Plain messages and
    prefix/text command invocations have no user-locale tier, since neither
    carries the author's Discord client locale.

    An override that cannot be read is skipped. So is one that is slow to load for an
    interaction, since Discord drops an interaction left unanswered for three seconds.
    """
    if isinstance(target, discord.Interaction) and user_install_only(target):
        return negotiate_locale(str(target.locale))
    # Duck-typed rather than `isinstance(target, discord.Interaction)` so lightweight
    # test doubles (see tests/support/discord.py) work without subclassing discord types.
    # A message's `interaction` only names the command it answered and carries no locale.
    interaction = (
        None
        if isinstance(target, discord.Message)
        else cast(Any, target if hasattr(target, "guild_locale") else getattr(target, "interaction", None))
    )
    guild = target.guild
    if guild is not None:
        guild_id = guild.id

        async def load_override() -> str | None:
            context = current_acting_context.get()
            if context is None:
                # Discord resolves localization while constructing requests, before action middleware.
                user = getattr(target, "author", None) or cast(discord.Interaction[Any], target).user
                context = ActingContext.direct(UserActor(discord_user_id=user.id, guild_id=guild_id))
            return await client.open(context).settings.get_locale(guild_id)

        override = None
        try:
            with anyio.fail_after(None if interaction is None else INTERACTION_LOCALE_BUDGET_SECONDS):
                override = await client.guild_locales.get(guild_id, load_override)
        except Exception:
            logger.warning("Could not read the language of guild %s", guild_id, exc_info=True)
        if override is not None:
            return negotiate_locale(override)

    if interaction is not None:
        if interaction.guild_locale is not None:
            return negotiate_locale(str(interaction.guild_locale))
        return negotiate_locale(str(interaction.locale))

    if guild is not None:
        return negotiate_locale(str(guild.preferred_locale))
    return DEFAULT_LOCALE


async def personal_localization(request: Request[Any, RedstoneSquid]) -> Localization:
    """Choose the reader's language even if they are acting on behalf of another account."""
    assert request.interaction is not None
    reader = UserActor(discord_user_id=request.user.id)
    preference = await request.client.open(ActingContext.direct(reader)).settings.personal_locale()
    return localization_for(preference or str(request.interaction.locale))


def publication_localization(client: RedstoneSquid, guild_id: int, override: str | None) -> Localization:
    """Resolve the destination server's language for a public post."""
    guild = client.get_guild(guild_id)
    preferred = str(guild.preferred_locale) if guild is not None else None
    return localization_for(override or preferred)


async def localization_resolver(source: RequestSource) -> Localization:
    """Resolve one installed bot invocation into its render-time localization."""
    client = cast(Any, DiscordUIRuntime.of(source).client)
    target = cast(discord.Interaction[Any] | commands.Context[Any] | discord.Message, source)
    locale = await resolve_locale(target, client)
    return localization_for(locale)


class SquidAppCommandTranslator(app_commands.Translator):
    """Translates slash command names, descriptions, and choices via `squid.core.i18n`."""

    @override
    async def load(self) -> None:
        # Discord installs the translator before connecting to the gateway.
        await anyio.to_thread.run_sync(preload_localizations)

    @override
    async def translate(
        self,
        string: app_commands.locale_str,
        locale: discord.Locale,
        context: app_commands.TranslationContext,
    ) -> str | None:
        resolved = negotiate_locale(str(locale))
        if resolved == DEFAULT_LOCALE:
            return None  # Let discord.py fall back to the source string.
        with localization_scope(localization_for(resolved)):
            message = string.extras.get("fluent_message")
            if field := string.extras.get("chrome_field"):
                message = Text(getattr(CHROME, field))
            if not isinstance(message, Text):
                return None
            return message.resolve()
