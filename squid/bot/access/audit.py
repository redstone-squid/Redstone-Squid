"""Browse recent permission changes."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.access.shared import DENIED, effect_text, unknown_author
from squid.bot.routes import AppNode, AppRequest
from squid.bot.ui import tr
from squid.core.permissions.domain.catalogue import PERM_AUDIT_VIEW
from squid.core.permissions.models import PermissionAuditEntry
from squid_i18n import Text, timestamp_text
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.access.screen import AccessScreen


class AuditTab(ui.Component[ComponentsV2Target, AppRequest]):
    """The guild's recent permission changes."""

    _allowed: bool = ui.state(True)
    _accounts: Mapping[int, ui.TextLike] = ui.state({}, opaque=True)
    _roles: Mapping[int, str] = ui.state({}, opaque=True)

    def __init__(self, access: AccessScreen) -> None:
        self._access = access
        self._browser = widgets.Browser[PermissionAuditEntry, ComponentsV2Target, AppRequest](
            (),
            key="permission-audit",
            identity=lambda row: str(row.id),
            label=self._action,
            summary=lambda row: Text.join(
                " · ", (self._action(row), self._actor(row), timestamp_text(row.at.to_stdlib(), style="d"))
            ),
            detail=self._detail,
            pagination=ui.pages.auto(size=8),
            title=tr(t"access-view-permission-audit = Audit log"),
            empty=tr(t"access-audit-empty = No permission changes are recorded."),
        )

    async def reload(self) -> None:
        access = self._access
        self._allowed = await access.grants.allows(PERM_AUDIT_VIEW)
        if not self._allowed:
            return
        admin = await access.admin()
        rows = await admin.audit(guild_id=access.guild_id, limit=50)
        self._accounts = await access.account_names(
            {
                identity
                for row in rows
                for identity in (row.actor_account_id, row.subject_id if row.subject_kind == "account" else None)
                if identity is not None
            }
        )
        # Rows can name another server's roles, so look names up across every server.
        self._roles = {role.id: role.name for role in await admin.roles()}
        self._browser.session.update(ui.sources.ListSource(rows, fixed_groups=True))

    @override
    def render(self) -> tuple[AppNode, ...]:
        return (self._browser,) if self._allowed else (ui.note(DENIED),)

    def _subject(self, row: PermissionAuditEntry) -> ui.TextLike:
        if row.subject_kind == "discord_role" and row.subject_id is not None:
            guild = self._access.bot.get_guild(row.subject_guild_id) if row.subject_guild_id else None
            role = guild.get_role(row.subject_id) if guild else None
            return role.name if role else tr(t"access-audit-deleted-discord-role = Deleted Discord role")
        return self._accounts.get(row.subject_id or 0) or tr(t"access-audit-unknown-member = Unknown member")

    def _action(self, row: PermissionAuditEntry) -> Text:
        details = row.details or {}
        role = (
            self._roles.get(row.role_id or 0)
            or details.get("slug")
            or tr(t"access-audit-deleted-bot-role = Deleted bot role")
        )
        target = self._subject(row)
        effect = effect_text(row.effect) if row.effect is not None else tr(t"access-audit-grant = Grant")
        rank = details.get("rank") if details.get("rank") is not None else tr(t"access-audit-unknown-rank = Unknown")
        included = details.get("included") or tr(t"access-audit-included-role = A bot role")
        pattern = row.pattern or ""
        operation = row.action
        return tr(t"""
            access-audit-action = {{ {operation} ->
                [role_assign] Assigned {role} to {target}
                [role_unassign] Removed {role} from {target}
                [grant] {effect} {pattern} for {target}
                [revoke] Removed {pattern} rule for {target}
                [role_rank] Set {role} to rank {rank}
                [role_compose] Added {included} to {role}
                [role_decompose] Removed {included} from {role}
                [role_create] Created {role}
                [role_withdraw] Removed {role}
                [role_delete] Removed {role}
                [role_include] Included {pattern} on {role}
                [role_exclude] Excluded {pattern} on {role}
                [role_pattern_remove] Cleared {pattern} on {role}
               *[other] {operation} {role} {pattern}
            }}
            """)

    def _actor(self, row: PermissionAuditEntry) -> ui.TextLike:
        return self._accounts.get(row.actor_account_id or 0) or unknown_author(row.actor_account_id)

    def _detail(self, row: PermissionAuditEntry) -> ui.semantic.Fields:
        return ui.fields(
            ui.field(tr(t"access-audit-change = Change"), self._action(row)),
            ui.field(tr(t"access-audit-changed-by = Changed by"), self._actor(row)),
            ui.field(tr(t"access-audit-when = When"), timestamp_text(row.at.to_stdlib())),
            ui.field(tr(t"access-view-reason = Reason"), row.reason or tr(t"access-audit-no-reason = None recorded")),
            ui.field(
                tr(t"access-audit-scope = Scope"),
                self._access.scope_name(row.scope_guild_id or (None if row.subject_kind else row.subject_guild_id)),
            ),
        )
