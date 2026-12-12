"""Load all cogs together to check reaction registration and command-name collisions.

Per-cog tags inspection cannot detect names claimed by two different cogs.
"""

import sys
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from functools import partial
from typing import Any

import discord
import pytest_asyncio
from discord.ext import commands

from squid.bot.app import DEVELOPMENT_EXTENSIONS, EXTENSIONS, RedstoneSquid
from squid.bot.extensions import Extension, ExtensionManager
from squid.bot.help_cog import DIRECTORY_CATEGORIES
from squid.bot.submission.cog import BuildCommands
from squid.core.voting.application import VoteService
from squid_i18n import Text, source_text
from tests.support.runtime import SchedulingRecorder
from tests.support.services import bot_application

LOADABLE = (*EXTENSIONS, *(name for name in DEVELOPMENT_EXTENSIONS if name.startswith("squid.")))
"""Every extension this repo owns, development-only ones included.

A cog that only loads in development mode can still collide with a production one, and would
do so on the developer's machine rather than in CI. `jishaku` is left out because it is third
party and need not be installed for these tests to mean anything.
"""


class RegistrationVotes(VoteService):
    def __init__(self) -> None:
        pass


@asynccontextmanager
async def _loaded_bot(extensions: Sequence[Extension]) -> AsyncGenerator[commands.Bot]:
    """Load the requested extensions, restoring imported modules when the context exits.

    `load_extension` builds a *fresh* module object and assigns it into `sys.modules`, rather than
    reusing the already-imported one. Without the restore, every other test in the session that had
    imported a name from one of these modules keeps a function whose globals belong to the old
    module object -- so `mock.patch` on the module path silently patches something that function
    can no longer see, and the real implementation runs instead.
    """
    before = dict(sys.modules)
    application = bot_application(votes=RegistrationVotes())
    bot = RedstoneSquid(lambda _context: application)
    bot.extension_manager = ExtensionManager(extensions)
    bot.background_tasks = SchedulingRecorder()
    try:
        async with bot:
            await bot.extension_manager.start(
                partial(commands.Bot.load_extension, bot), partial(commands.Bot.unload_extension, bot)
            )
            yield bot
    finally:
        for name, module in before.items():
            if sys.modules.get(name) is not module:
                sys.modules[name] = module


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def loaded_bot() -> AsyncGenerator[commands.Bot]:
    """Load production and development extensions together to check for collisions."""
    async with _loaded_bot(LOADABLE) as bot:
        yield bot


async def test_only_personal_and_catalogue_commands_support_user_installation(loaded_bot: commands.Bot) -> None:
    personal = {
        "search",
        "records",
        "fastest",
        "smallest",
        "creator",
        "specialists",
        "Creator Page",
        "account",
        "notifications",
        "settings",
        "help",
    }
    payloads = {command.name: command.to_dict(loaded_bot.tree) for command in loaded_bot.tree.get_commands()}
    assert personal <= payloads.keys()
    for name, payload in payloads.items():
        if name in personal:
            assert payload["integration_types"] == [0, 1], name
            assert payload["contexts"] == [0, 1, 2], name
        else:
            assert payload["integration_types"] == [0], name


async def test_every_extension_loads_onto_one_bot(loaded_bot: commands.Bot) -> None:
    assert set(loaded_bot.extensions) == {
        extension if isinstance(extension, str) else extension.module for extension in LOADABLE
    }


async def test_impersonation_controls_are_registered_and_localized(loaded_bot: commands.Bot) -> None:
    group = loaded_bot.tree.get_command("impersonate")
    assert isinstance(group, discord.app_commands.Group)
    assert {command.name for command in group.commands} == {"start", "inspect", "stop", "draft", "build"}
    _assert_localized(group)


async def test_submission_extension_reloads_with_its_own_command_group() -> None:
    """Loading after an ordinary import and repeated reloads must preserve every build command."""
    imported_group = BuildCommands.build_group
    imported_commands = tuple(imported_group.commands)
    extension = "squid.bot.submission.cog"
    async with _loaded_bot((extension,)) as bot:
        for _ in range(2):
            group = bot.tree.get_command("build")
            assert isinstance(group, discord.app_commands.Group)
            assert {command.name for command in group.commands} == {
                "browse",
                "saved",
                "submit",
                "drafts",
                "issues",
                "report-compatibility",
                "reports",
                "change-category",
            }
            assert all(
                isinstance(command, discord.app_commands.Command) and command.binding is bot.get_cog("BuildCommands")
                for command in group.commands
            )
            await bot.reload_extension(extension)
            assert bot.tree.get_command("build") is not group
        assert tuple(imported_group.commands) == imported_commands


async def test_the_error_browser_is_app_only(loaded_bot: commands.Bot) -> None:
    """Diagnostics use one private app-command screen; the deliberate owner failure stays hidden."""
    lookup = loaded_bot.tree.get_command("errors")
    raiser = loaded_bot.get_command("raise-error")

    assert lookup is not None
    assert raiser is not None
    assert lookup.module == "squid.bot.diagnostics.cog"
    assert type(raiser.cog).__name__ == "Admin"
    assert loaded_bot.get_command("e") is raiser
    assert loaded_bot.get_command("error") is None


def test_layout_showcase_is_development_only() -> None:
    assert "squid.bot.showcase.cog" not in EXTENSIONS
    assert "squid.bot.showcase.cog" in DEVELOPMENT_EXTENSIONS


async def test_the_help_directory_names_commands_that_exist(loaded_bot: commands.Bot) -> None:
    """The hand-maintained help directory must resolve names across both command trees.

    App-only commands such as polls require checking the application-command tree as well.
    """
    prefix_names = {command.name for command in loaded_bot.commands}
    app_names = {command.name for command in loaded_bot.tree.get_commands(type=discord.AppCommandType.chat_input)}
    listed = {name for _title, names in DIRECTORY_CATEGORIES for name in names}

    assert listed <= prefix_names | app_names
    assert "poll" not in prefix_names, "the directory would find `poll` anyway if it were not app-only"


def _assert_localized(
    command: discord.app_commands.Command[Any, ..., Any]
    | discord.app_commands.Group
    | discord.app_commands.ContextMenu,
) -> None:
    metadata: list[str | discord.app_commands.locale_str | None] = [command._locale_name]
    if isinstance(command, discord.app_commands.Command | discord.app_commands.Group):
        metadata.append(command._locale_description)
    if isinstance(command, discord.app_commands.Command):
        for parameter in command._params.values():
            metadata.extend([parameter._rename, parameter.description])
            metadata.extend(choice._locale_name for choice in parameter.choices or [])
    for value in metadata:
        assert isinstance(value, discord.app_commands.locale_str), command.qualified_name
        message = value.extras.get("fluent_message")
        assert isinstance(message, Text), (command.qualified_name, value.message)
        assert source_text(message, format="plain") == value.message
    if isinstance(command, discord.app_commands.Group):
        for child in command.commands:
            _assert_localized(child)


async def test_command_decorators_supply_localized_metadata(loaded_bot: commands.Bot) -> None:
    for command in loaded_bot.tree.get_commands():
        # Framework devtools use host-supplied chrome rather than the bot's Fluent catalog.
        if command.module and command.module.startswith("squid_ui."):
            continue
        _assert_localized(command)
