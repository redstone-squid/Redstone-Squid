"""Private operator commands for opening Discord workspaces under a debugging session."""

from typing import Self
from uuid import UUID

import discord

from squid.bot.app import RedstoneSquid
from squid.bot.i18n import to_locale_str
from squid.bot.submission.ui.controls import edit_build
from squid.bot.submission.ui.drafts.panel import DraftEditorScreen
from squid.bot.ui import text_node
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
        name=tr(t"impersonation-command-draft = draft"),
        description=tr(t"impersonation-command-draft-help = Open a draft in a debugging session"),
        defer="private",
        options={"session": _SESSION, "draft": _DRAFT},
    )
    async def draft(self, request: Request[Self, RedstoneSquid], session: str, draft: str) -> CommandResult:
        return await DraftEditorScreen.open_draft(request, _uuid(draft), session=_uuid(session))

    @group.command(
        name=tr(t"impersonation-command-build = build"),
        description=tr(t"impersonation-command-build-help = Open a build editor in a debugging session"),
        defer="private",
        options={"session": _SESSION, "build": _BUILD},
    )
    async def build(self, request: Request[Self, RedstoneSquid], session: str, build: int) -> None:
        await edit_build(request, build, session=_uuid(session))


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError:
        msg = "Enter a valid UUID."
        raise ValidationError(msg) from None


async def setup(bot: RedstoneSquid) -> None:
    await bot.add_cog(ImpersonationCommands(bot))
