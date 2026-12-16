"""The public command browser and information surface."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, cast

import discord
import pytest
from discord import app_commands
from discord.ext import commands

import squid_ui.ext.discord as sd
from squid.bot.help_cog import HelpCog, HelpScreen
from squid_ui.ext.discord import Cog, DiscordUIRuntime
from squid_ui.testing import render_tree, texts
from tests.support.discord import make_command_interaction


@app_commands.command()
async def example(_interaction: Any) -> None:
    """Explain the example command."""


@dataclass(frozen=True, slots=True)
class User:
    id: int = 42


@dataclass(frozen=True, slots=True)
class Client:
    source_code_url: str = "https://example.invalid/project"
    user: User = User()
    tree: sd.CommandTree[Any] = field(
        default_factory=lambda: sd.CommandTree(discord.Client(intents=discord.Intents.none()))
    )


def _client() -> Any:
    return cast(Any, Client())


def test_help_screen_renders_focused_and_missing_commands() -> None:
    focused = render_tree(HelpScreen(_client(), [cast(Any, example)], "example"))
    missing = render_tree(HelpScreen(_client(), [cast(Any, example)], "missing"))

    assert "`/example`" in texts(focused)
    assert any("No command named `missing`" in text for text in texts(missing))


async def _must_not_check_permissions(_context: Any) -> bool:
    pytest.fail("Help discovery must not run command permission checks")


class DiscoveryCommands(Cog[commands.Bot]):
    @commands.group()
    @commands.check(_must_not_check_permissions)
    async def build(self, ctx: commands.Context) -> None:
        """Work with builds."""

    @build.command()
    async def show(self, ctx: commands.Context) -> None:
        """Show a build."""

    @build.command(hidden=True, aliases=["i"])
    async def internal(self, ctx: commands.Context) -> None:
        """Internal build maintenance."""

    @commands.hybrid_group(hidden=True)
    async def dev(self, ctx: commands.Context) -> None:
        """Developer tools."""

    @dev.command(name="ui")
    async def inspect_ui(self, ctx: commands.Context) -> None:
        """Inspect the UI runtime."""

    @commands.command(name="s", hidden=True, aliases=["sync"])
    async def sync(self, ctx: commands.Context) -> None:
        """Sync application commands."""

    @app_commands.command()
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.check(_must_not_check_permissions)
    async def settings(self, interaction: discord.Interaction) -> None:
        """Configure the server."""

    maintenance = app_commands.Group(name="maintenance", description="Internal tools", extras={"help_hidden": True})

    @maintenance.command()
    async def repair(self, interaction: discord.Interaction) -> None:
        """Repair internal state."""


@asynccontextmanager
async def discovery_runtime() -> AsyncGenerator[DiscordUIRuntime[commands.Bot]]:
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.none(), owner_id=42)
    cast(Any, bot).source_code_url = None
    runtime = sd.install(bot)
    await bot.add_cog(DiscoveryCommands(bot))
    await bot.add_cog(HelpCog(cast(Any, bot)))
    try:
        yield runtime
    finally:
        await runtime.close()
        await bot.close()


async def test_personal_help_and_completion_only_list_user_commands() -> None:
    async with discovery_runtime() as runtime:
        cog = cast(HelpCog, runtime.client.get_cog("HelpCog"))
        interaction = make_command_interaction(
            runtime.client, name="help", user_install=True, guild_install=False, guild_id=100
        )
        assert [item.name for item in cog._all_commands(interaction)] == ["help"]
        choices = await cast(Any, cog.command_autocomplete)(interaction, "")
        assert [choice.value for choice in choices] == ["help"]


async def test_open_subcommand_help_and_return_to_the_group() -> None:
    async with discovery_runtime() as runtime:
        cog = cast(HelpCog, runtime.client.get_cog("HelpCog"))
        screen = HelpScreen(_client(), cog._all_commands(), None)
        async with sd.testing.stage(screen) as ui:
            await ui.select("commands.open", ["build"])
            await ui.select("commands-build.open", ["build show"])
            assert "## `/build show`" in ui.texts()
            assert "Show a build." in ui.texts()
            await ui.press("back")
            assert "## `/build`" in ui.texts()
            await ui.press("back")
            assert ui.is_visible("commands.open")
            assert not ui.is_visible("back")
