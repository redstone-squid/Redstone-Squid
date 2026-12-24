"""Explain Discord permissions for configured posting channels and role assignment."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import override

import discord

import squid_ui as ui
from squid.core.settings.domain.guild import CHANNEL_FIELDS, GuildSettings
from squid.core.starboard.models import StarboardConfig
from squid_i18n import Text, mention, tr
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.target_types import ComponentsV2Target

_SEND_MESSAGES = tr(t"permission-send-messages = Send Messages (or Send Messages in Threads)")
PERMISSION_LABELS = {
    "view_channel": tr(t"permission-view-channel = View Channel"),
    "read_message_history": tr(t"permission-read-history = Read Message History"),
    "embed_links": tr(t"permission-embed-links = Embed Links"),
    "send_messages": _SEND_MESSAGES,
    "send_messages_in_threads": _SEND_MESSAGES,
    "add_reactions": tr(t"permission-add-reactions = Add Reactions"),
    "manage_messages": tr(t"permission-manage-messages = Manage Messages"),
}
"""Discord's names for the channel permissions the bot checks, by `discord.Permissions` attribute."""


@dataclass(frozen=True, slots=True)
class PermissionFinding:
    title: Text
    detail: Text


class GuildPermissionDiagnostics(ui.Component[ComponentsV2Target, Request]):
    """Show a snapshot of effective permissions for posting channels and role assignment."""

    def __init__(
        self,
        guild: discord.Guild,
        settings: GuildSettings,
        boards: Sequence[StarboardConfig],
        *,
        redstoner_role_id: int | None = None,
    ) -> None:
        self.guild = guild
        findings = [
            self.channel(
                tr(t"permission-posting-channel = {key} posting"), getattr(settings, field), voting=key == "Vote"
            )
            for key, field in CHANNEL_FIELDS.items()
        ]
        for board in boards:
            if board.enabled:
                name = board.name
                findings.append(self.channel(tr(t"permission-starboard = Starboard: {name}"), board.channel_id))
        if redstoner_role_id is not None:
            findings.append(self.role(redstoner_role_id))
        self.findings = tuple(findings)

    def channel(self, title: Text, channel_id: int | None, *, voting: bool = False) -> PermissionFinding:
        if channel_id is None:
            return PermissionFinding(title, tr(t"permission-channel-unset = No channel configured."))
        channel = self.guild.get_channel_or_thread(channel_id)
        member = self.guild.me
        if channel is None:
            return PermissionFinding(
                title,
                tr(
                    t"permission-channel-unavailable = Access could not be checked. Confirm that the channel still exists and the bot can access it."
                ),
            )
        permissions = channel.permissions_for(member)
        required = [
            "view_channel",
            "read_message_history",
            "embed_links",
            "send_messages_in_threads" if isinstance(channel, discord.Thread) else "send_messages",
        ]
        if voting:
            required.append("add_reactions")
        missing = Text.join(", ", (PERMISSION_LABELS[name] for name in required if not getattr(permissions, name)))
        place = mention(channel_id, kind="channel")
        if missing:
            detail = tr(t"permission-channel-missing = {place}: missing {missing}.")
        elif isinstance(channel, discord.Thread) and (channel.archived or channel.locked):
            detail = tr(t"permission-thread-closed = {place}: the thread is archived or locked.")
        else:
            detail = tr(t"permission-channel-ready = {place}: required posting permissions are present.")
        return PermissionFinding(title, detail)

    def role(self, role_id: int) -> PermissionFinding:
        title = tr(t"permission-redstoner-role = Redstoner role assignment")
        role, member = self.guild.get_role(role_id), self.guild.me
        if role is None:
            detail = tr(t"permission-role-unavailable = The configured role or bot membership is unavailable.")
        elif not member.guild_permissions.manage_roles:
            detail = tr(t"permission-role-manage = Missing Manage Roles.")
        elif role.managed or role.is_default():
            detail = tr(t"permission-role-managed = Discord manages this role; the bot cannot assign it.")
        elif role >= member.top_role:
            detail = tr(t"permission-role-hierarchy = Move the bot's highest role above the configured Redstoner role.")
        else:
            detail = tr(
                t"permission-role-ready = The bot can assign the configured role to members below its highest role."
            )
        return PermissionFinding(title, detail)

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Request]:
        return (
            ui.note(
                tr(
                    t"permission-diagnostics-snapshot = Open Diagnostics again after changing roles or channel overrides. Source-channel access and individual member hierarchy may impose additional restrictions."
                )
            ),
            ui.heading(tr(t"permission-diagnostics-heading = Discord permissions")),
            ui.bullets(
                *(Text.join(" — ", (finding.title, finding.detail)) for finding in self.findings),
                key="permission-findings",
            ),
        )
