"""The access workspace, which composes the tabs its viewer may use."""

from collections.abc import Awaitable, Callable
from typing import Any, override

import discord

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.access.audit import AuditTab
from squid.bot.access.reference import ReferenceTab
from squid.bot.access.roles import RolesTab
from squid.bot.access.subject import SubjectTab
from squid.bot.app import RedstoneSquid
from squid.bot.edit_controller import EditController
from squid.bot.frame import Confirmation, ScreenFrame
from squid.bot.routes import AppRequest
from squid.bot.ui import tr
from squid.bot.utils.permissions import Grants
from squid.core.accounts.domain import IdentityProvider
from squid.core.actors import Actor
from squid.core.permissions.application.administration import PermissionAdministrationService
from squid.core.permissions.application.edits import PERMISSION_GRAPH, PermissionValues
from squid.core.permissions.domain.catalogue import (
    PERM_AUDIT_VIEW,
    PERM_GRANT_GLOBAL,
    PERM_GRANT_GUILD,
    PERM_NODE_VIEW,
    PERM_SUBJECT_INSPECT,
    ROLE_DEFINITION_MANAGE,
    ROLE_DEFINITION_MANAGE_GUILD,
)
from squid.core.permissions.domain.models import GuildListFilters
from squid.core.permissions.models import PermissionRole
from squid_i18n import mention
from squid_ui.ext.discord import ResponseSpec, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target

type ActorProvider = Callable[[], Awaitable[Actor]]


class AccessScreen(Screen[None, Any, RedstoneSquid]):
    """Browse and administer access in one guild, or bot-wide outside any guild.

    Each tab the viewer's grants allow reloads when it is selected and after every
    save, undo or redo. Mutation handlers recheck authorization and obtain a fresh
    administrative actor; the application service then enforces role rank, scope,
    and delegation limits.
    """

    policy = ResponseSpec(nav=ui.nav.jump, timeout=300, session=SessionSpec("access"))

    def __init__(
        self,
        bot: RedstoneSquid,
        *,
        guild_id: int | None,
        account_id: int | None,
        discord_role_id: int | None,
        subject_label: ui.TextLike,
        member_id: int | None = None,
        target_chosen: bool = True,
        guild_name: ui.TextLike,
        grants: Grants,
        actor: ActorProvider,
    ) -> None:
        self.bot = bot
        self.actor = actor
        self.guild_id = guild_id
        self.guild_name = guild_name
        self.grants = grants
        self.edits = EditController(bot, actor, self._refresh)
        self.confirmation = Confirmation(grants)
        self.navigation = widgets.Navigation()
        self.subject = SubjectTab(
            self,
            account_id=account_id,
            discord_role_id=discord_role_id,
            subject_label=subject_label,
            member_id=member_id,
            target_chosen=target_chosen,
        )
        self.roles = RolesTab(self)
        self.audit = AuditTab(self)
        self.reference = ReferenceTab(self)
        tabs: list[tuple[widgets.Tab[ComponentsV2Target, AppRequest], Callable[[], Awaitable[None]]]] = []
        if PERM_SUBJECT_INSPECT in grants or self.may_grant or self.may_manage_roles:
            subject = widgets.Tab("subject", tr(t"access-subject = Member or role access"), self.subject)
            tabs.append((subject, self.subject.reload))
        if self.may_manage_roles:
            tabs.append((widgets.Tab("roles", tr(t"access-roles-tab = Bot roles"), self.roles), self.roles.reload))
        if PERM_AUDIT_VIEW in grants:
            tabs.append((widgets.Tab("audit", tr(t"access-history = Audit log"), self.audit), self.audit.reload))
        if PERM_NODE_VIEW in grants and PERM_SUBJECT_INSPECT not in grants:
            reference = widgets.Tab("reference", tr(t"access-permission-list = Find a bot action"), self.reference)
            tabs.append((reference, self.reference.reload))
        self._reloads = {tab.key: reload for tab, reload in tabs}
        self.tabs = widgets.Tabs([tab for tab, _ in tabs], key="access-tabs", on_change=self._tab_changed)

    @property
    def may_grant(self) -> bool:
        return PERM_GRANT_GUILD in self.grants or PERM_GRANT_GLOBAL in self.grants

    @property
    def may_manage_roles(self) -> bool:
        return ROLE_DEFINITION_MANAGE_GUILD in self.grants or ROLE_DEFINITION_MANAGE in self.grants

    @property
    def guild(self) -> discord.Guild | None:
        return None if self.guild_id is None else self.bot.get_guild(self.guild_id)

    def scope_name(self, guild_id: int | None) -> ui.TextLike:
        """Name where a rule, assignment or audited change applies."""
        if guild_id is None:
            return tr(t"access-all-servers = All servers")
        if guild_id == self.guild_id:
            return self.guild_name
        guild = self.bot.get_guild(guild_id)
        return guild.name if guild else tr(t"access-another-server = Another server")

    async def admin(self) -> PermissionAdministrationService:
        """Open the service as the viewer. This fetches their current membership from Discord,
        so open it once per action."""
        return (await self.edits.application()).permission_admin

    @override
    async def on_load(self) -> None:
        await self._refresh()

    async def _refresh(self) -> None:
        """Reload the selected tab; the others reload when selected."""
        await self._reloads[self.tabs.machine_state.selected]()

    async def _tab_changed(self, event: widgets.TransitionEvent[widgets.TabsState, AppRequest]) -> None:
        self.confirmation.pending = None
        await self._refresh()

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        ui.provide(widgets.navigation.current, self.navigation)
        return ScreenFrame(
            body=self.tabs,
            interrupt=self.confirmation.pending,
            edits=self.edits,
            undo=True,
        )

    async def save(self, kind: str, values: PermissionValues, revision: int, label: ui.TextLike) -> None:
        await self.edits.bind(kind, PERMISSION_GRAPH, revision).save(values.edit_values(), label)

    async def roles_in_guild(self, admin: PermissionAdministrationService) -> tuple[PermissionRole, ...]:
        """The guild's roles and the global ones, or only the global ones outside a guild."""
        roles = await admin.roles(filters=GuildListFilters.for_guild(self.guild_id))
        return roles if self.guild_id is not None else tuple(role for role in roles if role.guild_id is None)

    async def account_names(self, ids: set[int]) -> dict[int, ui.TextLike]:
        if not ids:
            return {}
        accounts = await self.bot.current_application().accounts.get_accounts(tuple(ids))
        guild = self.guild
        names: dict[int, ui.TextLike] = {}
        for key, account in accounts.items():
            identity = account.most_recent_identity_for(IdentityProvider.DISCORD)
            member = guild.get_member(int(identity.subject)) if guild and identity else None
            names[key] = (
                member.display_name
                if member
                else next(
                    (i.display_name for i in account.identities if i.display_name),
                    mention(int(identity.subject)) if identity else tr(t"access-unlinked-account = Unlinked account"),
                )
            )
        return names
