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


async def test_every_extension_loads_onto_one_bot(loaded_bot: commands.Bot) -> None:
    assert set(loaded_bot.extensions) == {
        extension if isinstance(extension, str) else extension.module for extension in LOADABLE
    }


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
