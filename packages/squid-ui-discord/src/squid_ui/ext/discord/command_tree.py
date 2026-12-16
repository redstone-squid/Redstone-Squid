"""An application command tree that can mention its slash commands."""

import logging
from typing import Any, override

import discord
from discord import app_commands
from discord.abc import Snowflake
from squid_i18n import Text, discord_markup, inline_code

logger = logging.getLogger(__name__)


class CommandTree[ClientT: discord.Client](app_commands.CommandTree[ClientT]):
    """`app_commands.CommandTree` that remembers the IDs Discord assigned to its commands.

    A command mention needs the ID Discord assigned when the command was synced. The tree
    records the IDs returned by `sync` and `fetch_commands`, so call `fetch_commands` after
    login to learn about commands synced by an earlier process.
    """

    def __init__(self, client: ClientT, **kwargs: Any) -> None:
        super().__init__(client, **kwargs)
        # Top-level slash command IDs by name, for each guild and for global commands (None).
        self._command_ids: dict[int | None, dict[str, int]] = {}

    @override
    async def sync(self, *, guild: Snowflake | None = None) -> list[app_commands.AppCommand]:
        commands = await super().sync(guild=guild)
        self._remember(guild, commands)
        return commands

    @override
    async def fetch_commands(self, *, guild: Snowflake | None = None) -> list[app_commands.AppCommand]:
        commands = await super().fetch_commands(guild=guild)
        self._remember(guild, commands)
        return commands

    def _remember(self, guild: Snowflake | None, commands: list[app_commands.AppCommand]) -> None:
        self._command_ids[None if guild is None else guild.id] = {
            command.name: command.id for command in commands if command.type is discord.AppCommandType.chat_input
        }

    def mention(self, command: app_commands.Command[Any, ..., Any] | str, *, guild: Snowflake | None = None) -> Text:
        """Return text that puts `command` in the reader's message box when clicked.

        Prefer the command object. A qualified name such as "build submit" suits a module the
        command's own module imports; an unregistered name logs a warning. A copy synced to
        `guild` wins over the global command. Until the tree knows the command's ID, the text
        shows the command's name as code.
        """
        name = command if isinstance(command, str) else command.qualified_name
        if isinstance(command, str) and not isinstance(self._resolve(command), app_commands.Command):
            logger.warning("Mentioned an unregistered slash command", extra={"command": command})
        root = name.split(" ", 1)[0]
        for scope in (None if guild is None else guild.id, None):
            identifier = self._command_ids.get(scope, {}).get(root)
            if identifier is not None:
                return discord_markup(f"</{name}:{identifier}>")
        return self.unknown(name)

    @staticmethod
    def unknown(name: str) -> Text:
        """How a mention reads before the command's ID is known."""
        return inline_code(f"/{name}")

    def _resolve(self, name: str) -> object:
        root, *rest = name.split(" ")
        command: object = self.get_command(root)
        for part in rest:
            command = command.get_command(part) if isinstance(command, app_commands.Group) else None
        return command
