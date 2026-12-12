"""Every autocompleted command parameter must name a registered source.

A source id is a string written at the call site, so a typo or a renamed source produces a
dropdown that is silently always empty — the failure discord.py cannot catch for us, since it only
validates that the *parameter* exists. This walks the real command tree and checks the other half.
"""

import importlib
from typing import Any, cast

from discord import app_commands
from discord.ext import commands as ext_commands

from squid.core.cache import TtlCache
from squid.core.suggestions.application import SuggestionRegistry
from squid.core.suggestions.infrastructure.catalogue import build_registry

COMMAND_MODULES = [
    "squid.bot.admin_cog",
    "squid.bot.help_cog",
    "squid.bot.notifications_cog",
    "squid.bot.permissions_cog",
    "squid.bot.settings.cog",
    "squid.bot.starboard.cog",
    "squid.bot.catalogue.records",
    "squid.bot.catalogue.schematics.presentation",
    "squid.bot.submission.cog",
    "squid.bot.accounts.cog",
    "squid.bot.version_tracking_cog",
]


def discord_registry() -> SuggestionRegistry:
    stub = cast(Any, object())
    return build_registry(
        repository=stub,
        cache=TtlCache(),
        search=stub,
        versions=stub,
        tags=stub,
        starboards=stub,
        permission_roles=stub,
        notifications=stub,
        accounts=stub,
    )


def test_every_referenced_source_is_registered() -> None:
    sources: set[str] = set()

    def walk(command: object) -> None:
        if isinstance(command, app_commands.Group):
            for child in command.commands:
                walk(child)
            return
        for parameter in getattr(command, "_params", {}).values():
            source = getattr(parameter.autocomplete, "__squid_source__", None)
            if source is not None:
                sources.add(source)

    for module_name in COMMAND_MODULES:
        module = importlib.import_module(module_name)
        for attribute in list(vars(module).values()):
            if not isinstance(attribute, type):
                continue
            for member in vars(attribute).values():
                if isinstance(member, ext_commands.HybridCommand | ext_commands.HybridGroup):
                    if member.app_command is not None:
                        walk(member.app_command)
                elif isinstance(member, app_commands.Command | app_commands.Group):
                    walk(member)

    registry = discord_registry()
    assert sources
    assert not {source for source in sources if source not in registry}
