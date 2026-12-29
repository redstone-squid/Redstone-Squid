"""Private operator commands for opening Discord workspaces under a debugging session."""

import shlex
from itertools import islice
from typing import Any, Self
from uuid import UUID

import discord
from discord import app_commands

from squid.bot.actors import command_session
from squid.bot.app import RedstoneSquid
from squid.bot.i18n import to_locale_str
from squid.bot.submission.ui.controls import edit_build
from squid.bot.submission.ui.drafts.panel import DraftEditorScreen
from squid.bot.ui import text_node
from squid.core.actors import current_acting_context
from squid.core.errors import AuthorizationError, ValidationError
from squid_i18n import tr
from squid_ui.ext.discord import Cog, CommandResult, Group, Option, Request

_MEMBER = Option(
    name=tr(t"impersonation-option-member = member"),
    description=tr(t"impersonation-option-member-help = Member whose Squid account to use"),
)
_REASON = Option(
    name=tr(t"impersonation-option-reason = reason"),
    description=tr(t"impersonation-option-reason-help = Reason for debugging this account"),
)
_SESSION = Option(
    name=tr(t"impersonation-option-session = session"),
    description=tr(t"impersonation-option-session-help = Debugging session UUID"),
)
_DRAFT = Option(
    name=tr(t"impersonation-option-draft = draft"),
    description=tr(t"impersonation-option-draft-help = Submission draft UUID"),
)
_BUILD = Option(
    name=tr(t"impersonation-option-build = build"), description=tr(t"impersonation-option-build-help = Build ID")
)


class ImpersonationCommands(Cog[RedstoneSquid]):
    group = Group(
        name=to_locale_str(tr(t"impersonation-group-name = impersonate")),
        description=to_locale_str(tr(t"impersonation-group-description = Manage account debugging sessions")),
    )

    @group.command(
        name=tr(t"impersonation-command-start = start"),
        description=tr(t"impersonation-command-start-help = Start a debugging session for a guild member"),
        defer="private",
        options={"member": _MEMBER, "reason": _REASON},
    )
    async def start(self, request: Request[Self, RedstoneSquid], member: discord.Member, reason: str) -> None:
        if request.guild is None or member.guild.id != request.guild.id:
            raise AuthorizationError
        operator = await request.client.actors.resolve(request, refresh=True)
        target = await request.client.actors.resolve(member)
        session = await request.client.application_for(operator).impersonation.start(
            f"discord:{request.guild.id}:{request.user.id}",
            target.require_account_id(),
            reason,
            target_discord_id=member.id,
        )
        session_id = session.id
        await request.respond(
            text_node(tr(t"impersonation-started = Debugging session {session_id!s} is open for 15 minutes.")),
            audience="personal",
        )

    @group.command(
        name=tr(t"impersonation-command-inspect = inspect"),
        description=tr(t"impersonation-command-inspect-help = Inspect a debugging session"),
        defer="private",
        options={"session": _SESSION},
    )
    async def inspect(self, request: Request[Self, RedstoneSquid], session: str) -> None:
        if request.guild is None:
            raise AuthorizationError
        operator = await request.client.actors.resolve(request, refresh=True)
        record = await request.client.application_for(operator).impersonation.inspect(
            f"discord:{request.guild.id}:{request.user.id}", _uuid(session)
        )
        target_id = record.target_id
        ends = (record.revoked_at or record.expires_at).format_iso()
        await request.respond(
            text_node(tr(t"impersonation-details = Target account {target_id}. Session end {ends}.")),
            audience="personal",
        )

    @group.command(
        name=tr(t"impersonation-command-stop = stop"),
        description=tr(t"impersonation-command-stop-help = End a debugging session"),
        defer="private",
        options={"session": _SESSION},
    )
    async def stop(self, request: Request[Self, RedstoneSquid], session: str) -> None:
        if request.guild is None:
            raise AuthorizationError
        operator = await request.client.actors.resolve(request, refresh=True)
        await request.client.application_for(operator).impersonation.stop(
            f"discord:{request.guild.id}:{request.user.id}", _uuid(session)
        )
        await request.respond(text_node(tr(t"impersonation-closed = Session closed.")), audience="personal")

    @group.command(
        name=tr(t"impersonation-command-run = run"),
        description=tr(t"impersonation-command-run-help = Run a slash command as the selected member"),
        defer="private",
        options={
            "session": _SESSION,
            **{
                key: Option(description=tr(t"impersonation-file-help = Attachment to pass to the command"))
                for key in ("file", "file_2", "file_3", "file_4")
            },
            "command": Option(
                name=tr(t"impersonation-option-command = command"),
                description=tr(
                    t'impersonation-option-command-help = Command and options, e.g. search query="piston door"'
                ),
            ),
        },
    )
    async def run(
        self,
        request: Request[Self, RedstoneSquid],
        session: str,
        command: str,
        file: discord.Attachment | None = None,
        file_2: discord.Attachment | None = None,
        file_3: discord.Attachment | None = None,
        file_4: discord.Attachment | None = None,
    ) -> None:
        channel = request.channel
        if request.guild is None or not isinstance(channel, discord.abc.GuildChannel | discord.Thread):
            raise AuthorizationError
        try:
            words = shlex.split(command.strip().removeprefix("/"))
        except ValueError as error:
            raise ValidationError(str(error)) from None
        if not words or words[0] == self.group.name:
            msg = "Choose a slash command outside /impersonate."
            raise ValidationError(msg)
        name = words.pop(0)
        target = self.bot.tree.get_command(name, guild=request.guild) or self.bot.tree.get_command(name)
        while isinstance(target, app_commands.Group) and words:
            target = target.get_command(words.pop(0))
        if not isinstance(target, app_commands.Command):
            msg = "Enter a slash command including its subcommand."
            raise ValidationError(msg)

        session_id = _uuid(session)
        context, member = await self.bot.actors.command_context(request, session_id, f"command:{target.qualified_name}")
        with current_acting_context.set(context), command_session.set(session_id):
            files = [item for item in (file, file_2, file_3, file_4) if item is not None]
            arguments = await _arguments(target, words, request.guild, files)
            await request.invoke_as(target, member, channel.permissions_for(member), arguments)

    @run.autocomplete("command")
    async def commands(
        self, interaction: discord.Interaction[RedstoneSquid], current: str
    ) -> list[app_commands.Choice[str]]:
        names = (
            item.qualified_name
            for item in interaction.client.tree.walk_commands()
            if isinstance(item, app_commands.Command)
            and item.root_parent is not self.group
            and current.removeprefix("/").lower() in item.qualified_name
        )
        return [app_commands.Choice(name=name, value=name) for name in islice(names, 25)]

    @group.command(
        name=tr(t"impersonation-command-draft = draft"),
        description=tr(t"impersonation-command-draft-help = Open a draft in a debugging session"),
        defer="private",
        options={"session": _SESSION, "draft": _DRAFT},
    )
    async def draft(self, request: Request[Self, RedstoneSquid], session: str, draft: str) -> CommandResult:
        return await DraftEditorScreen.open(request, _uuid(draft), session=_uuid(session))

    @group.command(
        name=tr(t"impersonation-command-build = build"),
        description=tr(t"impersonation-command-build-help = Open a build editor in a debugging session"),
        defer="private",
        options={"session": _SESSION, "build": _BUILD},
    )
    async def build(self, request: Request[Self, RedstoneSquid], session: str, build: int) -> None:
        await edit_build(request, build, session=_uuid(session))


async def _arguments(
    command: app_commands.Command[Any, ..., Any],
    words: list[str],
    guild: discord.Guild,
    files: list[discord.Attachment],
) -> dict[str, object]:
    """Supply the validated, resolved option values Discord normally sends."""
    supplied: dict[str, str] = {}
    for word in words:
        key, separator, value = word.partition("=")
        if not separator or key in supplied:
            msg = 'Use each option once, for example query="piston door".'
            raise ValidationError(msg)
        supplied[key] = value

    result: dict[str, object] = {}
    for parameter in command.parameters:
        name = parameter.display_name
        if parameter.type is discord.AppCommandOptionType.attachment and files:
            result[name] = files.pop(0)
        elif name in supplied:
            try:
                result[name] = await _option(parameter, supplied.pop(name), guild)
            except ValueError, discord.NotFound:
                msg = f"Invalid value for {name}. {parameter.description}"
                raise ValidationError(msg) from None
        elif parameter.required:
            msg = f"Missing option {name}. {parameter.description}"
            raise ValidationError(msg)
    if supplied or files:
        msg = f"Unexpected options. /{command.qualified_name} accepts: {', '.join(p.display_name for p in command.parameters)}"
        raise ValidationError(msg)
    return result


async def _option(parameter: app_commands.Parameter, raw: str, guild: discord.Guild) -> object:
    kind = parameter.type
    option = discord.AppCommandOptionType
    if parameter.choices:
        for choice in parameter.choices:
            if raw in (choice.name, str(choice.value)):
                return choice.value
        raise ValueError
    if kind is option.boolean:
        if raw.lower() not in ("true", "false"):
            raise ValueError
        return raw.lower() == "true"
    if kind in (option.integer, option.number, option.string):
        value = int(raw) if kind is option.integer else float(raw) if kind is option.number else raw
        size = len(value) if isinstance(value, str) else value
        if not -(2**53) < size < 2**53:
            raise ValueError
        if parameter.min_value is not None and size < parameter.min_value:
            raise ValueError
        if parameter.max_value is not None and size > parameter.max_value:
            raise ValueError
        return value

    snowflake = int(raw.strip("<@!&#>"))
    if kind in (option.role, option.mentionable) and (role := guild.get_role(snowflake)):
        return role
    if kind in (option.user, option.mentionable):
        return guild.get_member(snowflake) or await guild.fetch_member(snowflake)
    if (
        kind is option.channel
        and (channel := guild.get_channel_or_thread(snowflake))
        and (not parameter.channel_types or channel.type in parameter.channel_types)
    ):
        return channel
    raise ValueError


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError:
        msg = "Enter a valid UUID."
        raise ValidationError(msg) from None


async def setup(bot: RedstoneSquid) -> None:
    await bot.add_cog(ImpersonationCommands(bot))
