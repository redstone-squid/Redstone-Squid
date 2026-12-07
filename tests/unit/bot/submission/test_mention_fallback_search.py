"""Scoping of the mention-fallback listener on the shared `on_command_error` event."""

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

from discord.ext import commands

from squid.bot.submission.cog import BuildCommands


@dataclass(frozen=True, slots=True)
class Command:
    qualified_name: str = "build submit"


@dataclass(frozen=True, slots=True)
class Context:
    command: Command = Command()
    message: None = None
    bot: None = None


async def test_a_real_command_error_passes_through_untouched() -> None:
    """Ignore errors from real commands so the shared error presenter can handle them."""
    context = Context()
    error = commands.CommandInvokeError(RuntimeError("the command itself failed"))

    result = await BuildCommands.mention_fallback_search(
        cast(Any, None), cast(commands.Context[Any], cast(Any, context)), error
    )

    assert result is None


async def test_non_mention_unknown_commands_are_ignored() -> None:
    context = SimpleNamespace(
        command=None,
        message=SimpleNamespace(content="!unknown"),
        bot=SimpleNamespace(user=SimpleNamespace(id=42)),
    )
    cog = SimpleNamespace(ui=SimpleNamespace(request=AsyncMock()))

    await BuildCommands.mention_fallback_search(cast(Any, cog), cast(Any, context), commands.CommandNotFound())

    cog.ui.request.assert_not_awaited()


async def test_unknown_subcommand_of_a_mentioned_group_is_ignored() -> None:
    context = SimpleNamespace(
        command=Command(qualified_name="build"),
        message=SimpleNamespace(content="<@42> build unknown"),
        bot=SimpleNamespace(user=SimpleNamespace(id=42)),
        invoked_parents=["build"],
        invoked_subcommand=None,
    )
    cog = SimpleNamespace(ui=SimpleNamespace(request=AsyncMock()))

    await BuildCommands.mention_fallback_search(cast(Any, cog), cast(Any, context), commands.CommandNotFound())

    cog.ui.request.assert_not_awaited()
