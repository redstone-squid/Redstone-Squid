"""Canonical permission and internal-role administration workspace."""

import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import Any, override

import discord

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.app import RedstoneSquid
from squid.bot.edit_controller import EditController
from squid.bot.frame import Confirmation, ScreenFrame
from squid.bot.lookup import pick
from squid.bot.routes import AppContent, AppNode, AppRequest
from squid.bot.ui import tr
from squid.bot.utils.accounts import get_or_create_discord_account_id
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.accounts.domain import IdentityProvider
from squid.core.actors import Actor, UserActor
from squid.core.permissions.application.administration import PermissionAdministrationService, effect_label
from squid.core.permissions.application.edits import (
    ASSIGNMENT_EDIT,
    BULK_ASSIGNMENT_EDIT,
    GRANT_EDIT,
    INCLUDE_EDIT,
    PATTERN_EDIT,
    PERMISSION_GRAPH,
    RANK_EDIT,
    ROLE_CREATE,
    ROLE_DELETE,
    AssignmentBatch,
    AssignmentValues,
    GrantValues,
    IncludeValues,
    PatternValues,
    PermissionValues,
    RankValues,
    RoleDeletionValues,
    RolePresenceValues,
)
from squid.core.permissions.domain import CATALOGUE, Decision, Effect, Reason
from squid.core.permissions.domain.catalogue import (
    PERM_AUDIT_VIEW,
    PERM_GRANT_GLOBAL,
    PERM_GRANT_GUILD,
    PERM_NODE_VIEW,
    PERM_SUBJECT_INSPECT,
    ROLE_DEFINITION_MANAGE,
    ROLE_DEFINITION_MANAGE_GUILD,
)
from squid.core.permissions.domain.models import (
    GuildListFilters,
    NodeScope,
    PatternMode,
    PermissionNode,
    PermissionSubjectFilters,
    RolePermissionSubject,
)
from squid.core.permissions.models import (
    PermissionAuditEntry,
    PermissionGrant,
    PermissionRole,
    PermissionRoleAssignment,
)
from squid.core.suggestions.domain import Suggestion
from squid_i18n import Text, md_tr, mention, timestamp_text
from squid_ui.ext.discord import ActionEvent, PressEvent, Request, ResponseSpec, Screen, SessionSpec, SubmitEvent
from squid_ui.ext.discord.target_types import ComponentsV2Target

type ActorProvider = Callable[[], Awaitable[Actor]]

_DENIED = tr(t"access-change-forbidden = You are no longer allowed to change access controls.")
ALL_SERVERS = tr(t"access-in-all-servers = all servers")
"""Where bot-wide access applies, worded to follow "in"."""
_CHANGES = {
    "allow": tr(t"access-ui-allow-action = Allow action"),
    "deny": tr(t"access-ui-deny-action = Deny action"),
    "forbid": tr(t"access-ui-always-deny-action = Always deny action"),
    "revoke": tr(t"access-ui-remove-rule = Remove rule"),
    "assign": tr(t"access-ui-assign-role = Assign role"),
    "unassign": tr(t"access-ui-remove-role = Remove role"),
}
_RULE_GRANTS = (PERM_GRANT_GUILD, PERM_GRANT_GLOBAL)
_ROLE_GRANTS = (ROLE_DEFINITION_MANAGE_GUILD, ROLE_DEFINITION_MANAGE)


@dataclass(frozen=True, slots=True, kw_only=True)
class AccessTarget:
    account_id: int | None
    discord_role_id: int | None
    scope_guild_id: int | None
    subject: ui.TextLike
    member_id: int | None
    revision: int


@dataclass(frozen=True)
class AccessChange:
    values: GrantValues | AssignmentValues
    revision: int
    subject: ui.TextLike
    member_id: int | None
    item: str
    operation: str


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
        self.subject = _SubjectTab(
            self,
            account_id=account_id,
            discord_role_id=discord_role_id,
            subject_label=subject_label,
            member_id=member_id,
            target_chosen=target_chosen,
        )
        self.roles = _RolesTab(self)
        self.audit = _AuditTab(self)
        self.reference = _ReferenceTab(self)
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


type _DirectRow = PermissionGrant | PermissionRoleAssignment


class _SubjectTab(ui.Component[ComponentsV2Target, AppRequest]):
    """Inspect one member or Discord role, and change its rules and bot roles."""

    _account_id: int | None = ui.state(None)
    _discord_role_id: int | None = ui.state(None)
    _subject_label: ui.TextLike = ui.state("", opaque=True)
    _member_id: int | None = ui.state(None)
    _target_chosen: bool = ui.state(True)
    _scope_key: str = ui.state("guild")
    _selected_pattern: tuple[str, int] | None = ui.state(None)
    _selected_role: tuple[PermissionRole, int] | None = ui.state(None)
    _action: str | None = ui.state(None)
    _revision: int = ui.state(0)
    _inspected: bool = ui.state(False)
    _problem: ui.TextLike | None = ui.state(None, opaque=True)
    _decisions: tuple[Decision, ...] = ui.state((), opaque=True)
    _allowed_count: int = ui.state(0)
    _has_direct: bool = ui.state(False)
    _authors: Mapping[int, ui.TextLike] = ui.state({}, opaque=True)

    def __init__(
        self,
        access: AccessScreen,
        *,
        account_id: int | None,
        discord_role_id: int | None,
        subject_label: ui.TextLike,
        member_id: int | None,
        target_chosen: bool,
    ) -> None:
        self._access = access
        # Where this tab sits, recorded at render for the Back steps its handlers open.
        self._scope: widgets.navigation.Scope = ()
        self._account_id = account_id
        self._discord_role_id = discord_role_id
        self._subject_label = subject_label
        self._member_id = member_id
        self._target_chosen = target_chosen
        self._privileges = widgets.Browser[Decision, ComponentsV2Target, AppRequest](
            (),
            key="privileges",
            identity=lambda d: d.node,
            label=lambda d: CATALOGUE[d.node].description,
            summary=lambda d: _privilege_summary(d, access.guild),
            detail=lambda d: ui.paragraph(_explanation(d, self._role_only)),
            pagination=ui.pages.auto(size=5),
            empty=tr(t"access-effective-empty = No allowed actions in your inspection scope."),
        )
        self._direct = widgets.Browser[_DirectRow, ComponentsV2Target, AppRequest](
            (),
            key="subject-access",
            identity=lambda row: f"{type(row).__name__}:{row.id}",
            label=_subject_item_label,
            summary=self._direct_summary,
            detail=lambda row: _subject_item_detail(row, access.scope_name(row.scope_guild_id)),
            pagination=ui.pages.auto(size=4),
            title=tr(t"access-view-rules-and-assignments = Direct rules and assigned bot roles"),
        )

    @property
    def grants(self) -> Grants:
        return self._access.grants

    @property
    def _role_only(self) -> bool:
        return self._discord_role_id is not None

    async def reload(self) -> None:
        actor = await self._access.actor()
        admin = self._access.bot.application_for(actor).permission_admin
        self._revision = await admin.revision()
        self._inspected = (
            self._target_chosen
            and PERM_SUBJECT_INSPECT in self.grants
            and await self.grants.allows(PERM_SUBJECT_INSPECT)
        )
        if self._inspected:
            await self._inspect(admin, actor.linked_account_id)

    async def _inspect(self, admin: PermissionAdministrationService, viewer_account_id: int | None) -> None:
        """Load the subject's effective privileges, direct rules and bot roles."""
        access = self._access
        guild = access.guild
        self._problem = None
        if guild is None and access.guild_id is not None:
            self._problem = tr(t"access-ui-this-server-is-unavailable = This server is unavailable.")
            return
        actor: UserActor | RolePermissionSubject
        if guild is None:
            assert self._member_id is not None
            user = access.bot.get_user(self._member_id) or await access.bot.fetch_user(self._member_id)
            actor = await access.bot.actors.resolve(user, account_id=self._account_id)
        elif self._discord_role_id is not None:
            if guild.get_role(self._discord_role_id) is None:
                self._problem = tr(
                    t"access-ui-that-discord-role-has-been-deleted = That Discord role has been deleted."
                )
                return
            actor = RolePermissionSubject(guild_id=guild.id, discord_role_ids=frozenset({self._discord_role_id}))
        else:
            assert self._member_id is not None
            try:
                member = await guild.fetch_member(self._member_id)
            except discord.NotFound:
                self._problem = tr(t"access-ui-this-member-has-left-the-server = This member has left the server.")
                return
            actor = await access.bot.actors.resolve(member, account_id=self._account_id)
        global_admin = await self.grants.allows(PERM_GRANT_GLOBAL, ROLE_DEFINITION_MANAGE)
        visible = tuple(n.name for n in CATALOGUE.values() if global_admin or n.scope is NodeScope.GUILD)
        decisions = (await access.bot.current_application().permissions.check(actor, *visible)).decisions
        allowed = tuple(d for d in decisions if d.allowed and (not self._role_only or d.decisive_rule))
        target = PermissionSubjectFilters.for_subject(self._account_id, self._discord_role_id)
        rules = tuple(
            r
            for r in await admin.rules_for(filters=target)
            if global_admin
            or (
                r.scope_guild_id in (None, access.guild_id)
                and (any(n.scope is NodeScope.GUILD for n in CATALOGUE.expand(r.pattern)))
            )
        )
        assignments = tuple(
            row
            for row in await admin.assignments_for(filters=target)
            if global_admin or row.scope_guild_id in (None, access.guild_id)
        )
        authors = await access.account_names(
            {r.granted_by_account_id for r in (*rules, *assignments) if r.granted_by_account_id is not None}
        )
        if viewer_account_id is not None:
            authors[viewer_account_id] = tr(t"access-you = you")
        self._decisions = decisions
        self._allowed_count = len(allowed)
        self._authors = authors
        self._has_direct = bool(rules or assignments)
        self._privileges.session.update(ui.sources.ListSource(allowed, fixed_groups=True))
        self._direct.session.update(ui.sources.ListSource((*rules, *assignments), fixed_groups=True))

    @override
    def render(self) -> AppContent:
        self._scope = ui.use(widgets.navigation.scope, default=())
        nodes: list[ui.Conditional[AppNode]] = list(self._target_controls())
        if not self._target_chosen:
            nodes.append(
                ui.note(
                    tr(
                        t"access-ui-select-the-member-or-discord-role-whose-access-you-want-to-manage = Select the member or Discord role whose access you want to manage."
                    )
                )
            )
            return tuple(nodes)
        if self._inspected:
            nodes.extend(self._inspection())
        nodes.extend(self._subject_forms())
        if not self._access.may_grant and PERM_SUBJECT_INSPECT in self.grants:
            nodes.append(
                ui.actions(
                    ui.action(tr(t"access-find = Find a bot action"), self._choose_permission, key="action"),
                    key="find-action",
                    overflow="menu",
                )
            )
        return tuple(nodes)

    def _inspection(self) -> AppContent:
        if self._problem is not None:
            return (ui.note(self._problem),)
        server = self._access.guild_name
        count = self._allowed_count
        selected = next((d for d in self._decisions if d.node == self._action), None)
        return (
            ui.heading(tr(t"access-effective-title = Effective privileges in {server} ({count})")).keep_with_next(),
            self._privileges,
            self._direct
            if self._has_direct
            else ui.note(tr(t"access-direct-empty = No directly assigned permissions or bot roles.")),
            bool(selected) and ui.paragraph(_explanation(selected, self._role_only)),
        )

    def _direct_summary(self, row: _DirectRow) -> Text:
        name = _subject_item_label(row)
        effect = (
            _effect(row.effect) if isinstance(row, PermissionGrant) else tr(t"access-assigned-role = Assigned bot role")
        )
        where = self._access.scope_name(row.scope_guild_id)
        author = self._authors.get(row.granted_by_account_id or 0, _audit_actor_fallback(row.granted_by_account_id))
        return tr(t"access-subject-rule-summary = {name} · {effect} · {where} · by {author}")

    @property
    def _scope_id(self) -> int | None:
        return _scope(self._scope_key, self._access.guild_id)

    def _target_controls(self) -> AppContent:
        subject = self._subject_label
        server = self._access.guild_name if self._scope_id is not None else ALL_SERVERS
        in_guild = self._access.guild_id is not None
        return (
            ui.heading(
                md_tr(t"access-target = {subject} in {server}")
                if self._target_chosen
                else tr(t"access-who = Whose access?")
            ),
            ui.entity_picker(
                key="access-target",
                entity_type=ui.entity.EntityType.MENTIONABLE if in_guild else ui.entity.EntityType.USER,
                on_change=self._change_subject,
                placeholder=tr(t"access-change-subject = Change member or Discord role")
                if self._target_chosen
                else tr(t"access-target-picker = Choose a member or Discord role"),
            ),
            self._target_chosen
            and in_guild
            and PERM_GRANT_GLOBAL in self.grants
            and ui.choices(
                ui.choice(tr(t"access-view-this-server = This server"), key="guild"),
                ui.choice(tr(t"access-all-servers = All servers"), key="global"),
                key="access-scope",
                selection=(self._scope_key,),
                on_change=self._change_scope,
            ),
        )

    async def _change_subject(self, event: ui.EntityEvent[AppRequest]) -> None:
        target = event.selected[0]
        guild = event.context.guild
        if not isinstance(target.id, int):
            return
        if target.kind is ui.entity.EntityKind.ROLE:
            if guild is None:
                return
            role = guild.get_role(target.id)
            if role is None:
                await event.notice(tr(t"access-role-unavailable = That role is no longer available."))
                return
            self._account_id, self._discord_role_id = None, role.id
            self._member_id = None
            self._subject_label = role.name
        else:
            account = await get_or_create_discord_account_id(
                event.context.client.current_application().accounts, target.id
            )
            self._account_id, self._discord_role_id = account, None
            self._member_id = target.id
            user = guild.get_member(target.id) if guild else event.context.client.get_user(target.id)
            self._subject_label = user.display_name if user else mention(target.id)
        self._target_chosen = True
        await self._reset_selection(new_subject=True)

    async def _change_scope(self, event: ui.ChoiceEvent) -> None:
        self._scope_key = event.selected[0]
        await self._reset_selection()

    async def _reset_selection(self, *, new_subject: bool = False) -> None:
        access = self._access
        access.confirmation.pending = None
        self._action = None
        self._selected_role = None
        self._selected_pattern = None
        access.navigation.leave(self)
        access.edits.forget((PERMISSION_GRAPH.identity,))
        if new_subject:
            # Another subject's lists start closed, at the first page.
            for browser in (self._privileges, self._direct):
                browser.session.reset(ui.sources.ListSource((), fixed_groups=True))
                access.navigation.leave(browser)
        await self.reload()

    def _entered(self) -> None:
        def close() -> None:
            self._action = None
            self._selected_role = None
            self._selected_pattern = None

        self._access.navigation.enter(
            self,
            scope=self._scope,
            is_open=lambda: self._selected_role is not None or self._selected_pattern is not None,
            close=close,
        )

    def _access_target(self, revision: int) -> AccessTarget:
        return AccessTarget(
            account_id=self._account_id,
            discord_role_id=self._discord_role_id,
            scope_guild_id=self._scope_id,
            subject=self._subject_label,
            member_id=self._member_id,
            revision=revision,
        )

    def _subject_forms(self) -> tuple[AppNode, ...]:
        may_grant, may_manage_roles = self._access.may_grant, self._access.may_manage_roles
        if not (may_grant or may_manage_roles):
            return ()
        nodes: list[AppNode] = [
            ui.actions(
                may_grant
                and ui.action(
                    tr(t"access-choose-permission = Change one action"),
                    self._choose_permission,
                    key="choose-permission",
                ),
                may_manage_roles
                and ui.action(
                    tr(t"access-choose-role = Assign or remove a bot role"), self._choose_role, key="choose-role"
                ),
                may_grant
                and ui.form_trigger(
                    tr(t"access-custom-pattern = Advanced permission pattern"),
                    _RuleForm().spec(),
                    key="custom-pattern",
                    on_submit=partial(self._change_rule, target=self._access_target(self._revision)),
                ),
                key="subject-forms",
                overflow="menu",
            ),
        ]
        if may_grant and self._selected_pattern is not None:
            pattern, revision = self._selected_pattern
            nodes.extend(
                (
                    ui.note(CATALOGUE[pattern].description if pattern in CATALOGUE else pattern),
                    ui.form_trigger(
                        tr(t"access-view-change-direct-rule = Set or remove this permission"),
                        _without(_RuleForm().spec(), "pattern"),
                        key="rule",
                        on_submit=partial(self._change_rule, target=self._access_target(revision), pattern=pattern),
                    ),
                )
            )
        if may_manage_roles and self._selected_role is not None:
            role, revision = self._selected_role
            nodes.extend(
                (
                    ui.note(role.name),
                    ui.form_trigger(
                        tr(t"access-view-change-role-assignment = Assign or remove this role"),
                        _without(_AssignmentForm().spec(), "slug"),
                        key="assignment",
                        on_submit=partial(self._change_assignment, target=self._access_target(revision), role=role),
                    ),
                )
            )
        return tuple(nodes)

    async def _choose_permission(self, event: PressEvent[RedstoneSquid]) -> None:
        revision = self._revision

        async def selected(_event: ActionEvent, item: Suggestion) -> None:
            self._action = item.value
            self._selected_role = None
            self._selected_pattern = (item.value, revision)
            self._entered()
            await self.reload()

        await pick(event, "permission_nodes", tr(t"access-find = Find a bot action"), selected)

    async def _choose_role(self, event: PressEvent[RedstoneSquid]) -> None:
        revision = self._revision

        async def selected(source: ActionEvent, item: Suggestion) -> None:
            roles = await self._access.roles_in_guild(await self._access.admin())
            role = next((role for role in roles if str(role.id) == item.value), None)
            if role is None:
                await source.notice(tr(t"access-role-unavailable = That role is no longer available."))
                return
            self._selected_pattern = None
            self._action = None
            self._selected_role = (role, revision)
            self._entered()
            await self.reload()

        await pick(event, "permission_role_ids", tr(t"access-choose-role = Assign or remove a bot role"), selected)

    @requires_grant(PERM_GRANT_GUILD, PERM_GRANT_GLOBAL, denied=_DENIED)
    async def _change_rule[ContextT](
        self,
        event: ui.SubmitEvent[ContextT],
        *,
        target: AccessTarget,
        pattern: str | None = None,
    ) -> None:
        effect = {"allow": Effect.ALLOW, "deny": Effect.DENY, "forbid": Effect.FORBID}.get(
            str(event.values["operation"])
        )
        values = GrantValues(
            pattern=pattern or str(event.values["pattern"]),
            effect=effect,
            account_id=target.account_id,
            discord_role_id=target.discord_role_id,
            guild_id=self._access.guild_id,
            scope_guild_id=target.scope_guild_id,
            reason=str(event.values.get("reason") or "") or None,
        )
        self._review_change(
            AccessChange(
                values,
                target.revision,
                target.subject,
                target.member_id,
                pattern or str(event.values["pattern"]),
                str(event.values["operation"]),
            )
        )

    @requires_grant(ROLE_DEFINITION_MANAGE_GUILD, ROLE_DEFINITION_MANAGE, denied=_DENIED)
    async def _change_assignment[ContextT](
        self,
        event: ui.SubmitEvent[ContextT],
        *,
        target: AccessTarget,
        role: PermissionRole,
    ) -> None:
        values = AssignmentValues(
            role_id=role.id,
            present=event.values["operation"] == "assign",
            account_id=target.account_id,
            discord_role_id=target.discord_role_id,
            guild_id=self._access.guild_id,
            scope_guild_id=target.scope_guild_id,
            reason=str(event.values.get("reason") or "") or None,
        )
        self._review_change(
            AccessChange(
                values, target.revision, target.subject, target.member_id, role.name, str(event.values["operation"])
            )
        )

    def _review_change(self, review: AccessChange) -> None:
        verb = _CHANGES[review.operation]
        where = self._access.scope_name(review.values.scope_guild_id)
        rule = isinstance(review.values, GrantValues)
        self._access.confirmation.ask(
            tr(t"access-ui-review-access-change = Review access change"),
            ui.fields(
                ui.field(tr(t"access-ui-change = Change"), verb),
                ui.field(tr(t"access-ui-for = For"), review.subject),
                ui.field(
                    tr(t"access-ui-action-or-bot-role = Action or bot role"),
                    CATALOGUE[review.item].description if rule and review.item in CATALOGUE else review.item,
                ),
                ui.field(tr(t"access-ui-where = Where"), where),
                ui.field(
                    tr(t"access-ui-reason = Reason"),
                    review.values.reason or tr(t"access-ui-none-given = None given"),
                ),
            ),
            confirm=verb,
            on_confirm=partial(self._confirm_change, review),
            note=tr(
                t"access-ui-removing-a-rule-leaves-any-access-from-other-rules-in-place = Removing a rule leaves any access from other rules in place."
            )
            if review.operation == "revoke"
            else tr(
                t"access-ui-bot-wide-rules-can-have-different-outcomes-in-each-server = Bot-wide rules can have different outcomes in each server."
            )
            if review.values.scope_guild_id is None
            else tr(
                t"access-ui-this-change-applies-in-the-selected-server = This change applies in the selected server."
            ),
            requires=_RULE_GRANTS if rule else _ROLE_GRANTS,
            denied=_DENIED,
            tone=ui.Tone.NEUTRAL,
            key="review",
        )

    async def _confirm_change(self, review: AccessChange, event: ActionEvent[RedstoneSquid]) -> None:
        rule = isinstance(review.values, GrantValues)
        guild = self._access.guild
        role_id = review.values.discord_role_id
        in_guild = self._access.guild_id is not None
        if (in_guild and guild is None) or (role_id is not None and (guild is None or guild.get_role(role_id) is None)):
            await event.notice(
                tr(
                    t"access-ui-the-server-or-discord-role-is-no-longer-available = The server or Discord role is no longer available."
                )
            )
            return
        if guild is not None and review.member_id is not None:
            try:
                await guild.fetch_member(review.member_id)
            except discord.NotFound:
                await event.notice(tr(t"access-ui-this-member-has-left-the-server = This member has left the server."))
                return
        label = Text.join(" · ", (_CHANGES[review.operation], review.item, review.subject))
        await self._access.save(GRANT_EDIT if rule else ASSIGNMENT_EDIT, review.values, review.revision, label)
        await event.notice(label)


class _RolesTab(ui.Component[ComponentsV2Target, AppRequest]):
    """List the guild's bot roles. A role opens to subtabs for its settings, actions and recipients."""

    rank: int = ui.state(0)
    revision: int = ui.state(0)
    roles: tuple[PermissionRole, ...] = ui.state((), opaque=True)

    def __init__(self, access: AccessScreen) -> None:
        self.access = access
        self._browser = widgets.Browser[PermissionRole, ComponentsV2Target, AppRequest](
            (),
            key="roles",
            identity=lambda role: str(role.id),
            label=lambda role: role.name,
            summary=_role_summary,
            detail=self._workspace,
            pagination=ui.pages.auto(size=8),
            title=tr(t"access-view-internal-roles = Manage bot roles"),
            empty=tr(t"access-role-list-empty = No internal roles are visible in this server."),
        )
        # Kept for the session, so a role keeps its subtab and recipients across saves.
        self._workspaces: dict[int, _RoleWorkspace] = {}

    @property
    def grants(self) -> Grants:
        return self.access.grants

    def role(self, role_id: int) -> PermissionRole | None:
        return next((role for role in self.roles if role.id == role_id), None)

    async def reload(self) -> None:
        admin = await self.access.admin()
        self.revision = await admin.revision()
        self.rank = (await admin.resolve_actor()).require_permission_rank()
        self.roles = await self.access.roles_in_guild(admin)
        self._browser.session.update(ui.sources.ListSource(self.roles, fixed_groups=True))
        for workspace in self._workspaces.values():
            workspace.reload(admin)

    @override
    def render(self) -> tuple[AppNode, ...]:
        if self._browser.opened is not None:
            return (self._browser,)
        rank = self.rank
        return (
            ui.note(tr(t"access-rank-status = Your management rank: {rank}")),
            ui.actions(
                ui.form_trigger(
                    tr(t"access-view-create-internal-role = Create a bot role"),
                    self._create_role_form(),
                    key="create-role",
                    on_submit=partial(self._create_role, revision=self.revision),
                ),
                key="role-forms",
                overflow="menu",
            ),
            self._browser,
        )

    def _workspace(self, role: PermissionRole) -> _RoleWorkspace:
        if (workspace := self._workspaces.get(role.id)) is None:
            workspace = self._workspaces[role.id] = _RoleWorkspace(self, role.id)
        return workspace

    def _create_role_form(self) -> ui.forms.FormSpec[Request[Any, Any]]:
        form = _CreateRoleForm().spec()
        rank = self.rank
        form = replace(
            form,
            items=tuple(
                replace(field, description=tr(t"access-rank-limit = Your management rank is {rank}. Use a lower rank."))
                if isinstance(field, ui.forms.IntField) and field.key == "rank"
                else field
                for field in form.items
            ),
        )
        if (
            self.access.guild_id is not None
            and ROLE_DEFINITION_MANAGE in self.grants
            and ROLE_DEFINITION_MANAGE_GUILD in self.grants
        ):
            return form
        return _without(form, "scope")

    @requires_grant(ROLE_DEFINITION_MANAGE_GUILD, ROLE_DEFINITION_MANAGE, denied=_DENIED)
    async def _create_role[ContextT](self, event: ui.SubmitEvent[ContextT], *, revision: int) -> None:
        admin = await self.access.admin()
        guild_id = self.access.guild_id
        form = _CreateRoleForm.from_submission(event)
        scope = str(event.values.get("scope") or ("global" if ROLE_DEFINITION_MANAGE in self.grants else "guild"))
        slug = form.slug
        if not slug:
            stem = re.sub(r"[^a-z0-9]+", "-", form.name.lower()).strip("-")[:28]
            if not stem or not stem[0].isalpha():
                stem = f"role-{stem}"[:28]
            if len(stem) < 2:
                stem += "-role"
            existing = {
                role.slug for role in await admin.roles(filters=GuildListFilters.for_guild(_scope(scope, guild_id)))
            }
            slug = stem
            suffix = 2
            while slug in existing:
                tail = f"-{suffix}"
                slug = stem[: 32 - len(tail)] + tail
                suffix += 1
        label = md_tr(t"access-view-created-internal-role = Created internal role **{slug}**.")
        await self.access.save(
            ROLE_CREATE,
            RolePresenceValues(
                role_id=await admin.reserve_role_identity(),
                slug=slug,
                name=form.name,
                rank=form.rank,
                guild_id=_scope(scope, guild_id),
            ),
            revision,
            label,
        )
        await event.notice(label)


class _RoleWorkspace(ui.Component[ComponentsV2Target, AppRequest]):
    """One bot role's settings, granted actions and recipients, from the roles tab's latest list."""

    def __init__(self, roles: _RolesTab, role_id: int) -> None:
        self._roles = roles
        self._role_id = role_id
        self._actions = widgets.Browser[PermissionNode, ComponentsV2Target, AppRequest](
            (),
            key="permission-catalogue",
            identity=lambda node: node.name,
            label=lambda node: node.description,
            summary=lambda node: node.name,
            detail=lambda node: ui.fields(
                ui.field(tr(t"access-view-scope = Where this applies"), node.scope.value),
                ui.field(tr(t"access-view-default = Default"), node.default.value),
                ui.field(tr(t"access-view-description = Description"), node.description),
            ),
            pagination=ui.pages.auto(size=8),
            empty=tr(t"access-permission-catalogue-empty = This role grants no actions."),
        )
        self._recipients = _RoleRecipients(roles, role_id)
        self._tabs = widgets.Tabs(
            (
                widgets.Tab("settings", tr(t"access-role-settings = Settings"), self._settings),
                widgets.Tab("actions", tr(t"access-role-actions = Granted actions"), self._actions),
                widgets.Tab("assign", tr(t"access-role-assign = Assign"), self._recipients),
            ),
            key="role-tabs",
        )

    @property
    def grants(self) -> Grants:
        return self._roles.grants

    @property
    def _access(self) -> AccessScreen:
        return self._roles.access

    def reload(self, admin: PermissionAdministrationService) -> None:
        if (role := self._roles.role(self._role_id)) is not None:
            leaves = admin.resolved_leaves(role, self._roles.roles)
            self._actions.session.update(ui.sources.ListSource(tuple(CATALOGUE[name] for name in leaves)))

    @override
    async def on_load(self) -> None:
        self.reload(await self._access.admin())

    @override
    def render(self) -> tuple[AppNode, ...]:
        role = self._roles.role(self._role_id)
        if role is None:
            return (ui.note(tr(t"access-ui-this-role-has-been-deleted = This role has been deleted.")),)
        return (ui.heading(role.name).keep_with_next(), ui.note(_role_summary(role)), self._tabs)

    def _settings(self) -> tuple[AppNode, ...]:
        role = self._roles.role(self._role_id)
        if role is None:
            return ()
        revision = self._roles.revision
        rank = self._roles.rank
        return (
            _role_detail(role, self._roles.roles),
            ui.actions(
                ui.form_trigger(
                    tr(t"access-view-set-rank = Set rank"),
                    ui.forms.FormSpec[AppRequest](
                        role.name,
                        (
                            ui.forms.IntField(
                                key="rank",
                                label=tr(t"access-view-management-rank = Management rank"),
                                minimum=0,
                                maximum=999,
                                description=tr(t"access-rank-description = Your management rank is {rank}."),
                                default=role.rank,
                            ),
                        ),
                    ),
                    key="rank",
                    on_submit=partial(self._rank_selected, revision),
                ),
                *(
                    ui.action(label, partial(self._pick_role_value, role, operation, revision), key=operation)
                    for operation, label in _ROLE_ACTIONS
                    if operation not in {"rank", "delete"}
                ),
                ui.action(
                    tr(t"access-view-delete-role = Delete role"),
                    partial(self._delete_selected, role, revision),
                    key="delete",
                    tone=ui.Tone.DANGER,
                ),
                key="role-actions",
                overflow="menu",
            ),
            ui.form_trigger(
                tr(t"access-custom-pattern = Advanced permission pattern"),
                _RolePatternForm().spec(),
                key="custom-pattern",
                on_submit=partial(self._custom_role_pattern, revision),
            ),
        )

    @requires_grant(ROLE_DEFINITION_MANAGE_GUILD, ROLE_DEFINITION_MANAGE, denied=_DENIED)
    async def _custom_role_pattern(self, revision: int, event: SubmitEvent) -> None:
        form = _RolePatternForm.from_submission(event)
        await self._access.save(
            PATTERN_EDIT,
            PatternValues(
                role_id=self._role_id,
                pattern=form.pattern,
                mode={"include": PatternMode.INCLUDE, "exclude": PatternMode.EXCLUDE}.get(form.operation),
            ),
            revision,
            tr(t"access-view-internal-role-updated = Internal role updated."),
        )

    @requires_grant(ROLE_DEFINITION_MANAGE_GUILD, ROLE_DEFINITION_MANAGE, denied=_DENIED)
    async def _rank_selected(self, revision: int, event: SubmitEvent[RedstoneSquid]) -> None:
        await self._access.save(
            RANK_EDIT,
            RankValues(role_id=self._role_id, rank=int(str(event.values["rank"]))),
            revision,
            tr(t"access-view-internal-role-updated = Internal role updated."),
        )

    async def _pick_role_value(
        self, role: PermissionRole, operation: str, revision: int, event: PressEvent[RedstoneSquid]
    ) -> None:
        composing = operation in {"compose", "decompose"}

        async def selected(source: ActionEvent, item: Suggestion) -> None:
            if not await self.grants.confirm(source, *_ROLE_GRANTS, denied=_DENIED):
                return
            label = tr(t"access-view-internal-role-updated = Internal role updated.")
            if composing:
                roles = await self._access.roles_in_guild(await self._access.admin())
                included = next((role for role in roles if str(role.id) == item.value), None)
                if included is None:
                    await source.notice(tr(t"access-role-unavailable = That role is no longer available."))
                    return
                await self._access.save(
                    INCLUDE_EDIT,
                    IncludeValues(role_id=role.id, included_id=included.id, present=operation == "compose"),
                    revision,
                    label,
                )
            else:
                await self._access.save(
                    PATTERN_EDIT,
                    PatternValues(
                        role_id=role.id,
                        pattern=item.value,
                        mode={"include": PatternMode.INCLUDE, "exclude": PatternMode.EXCLUDE}.get(operation),
                    ),
                    revision,
                    label,
                )

        await pick(
            event,
            "permission_role_ids" if composing else "permission_patterns",
            role.name,
            selected,
            confirm=dict(_ROLE_ACTIONS)[operation],
        )

    async def _delete_selected(self, role: PermissionRole, revision: int, _event: PressEvent[RedstoneSquid]) -> None:
        slug = role.slug
        self._access.confirmation.ask(
            tr(t"access-view-delete-internal-role = Delete internal role"),
            md_tr(t"access-view-delete-and-its-assignments = Delete **{slug}** and its assignments?"),
            confirm=tr(t"access-view-delete-role = Delete role"),
            on_confirm=partial(self._delete_role, slug, revision),
            note=tr(t"access-role-delete-warning = Deleting an internal role removes every assignment of it."),
            requires=_ROLE_GRANTS,
            denied=_DENIED,
            key="delete-role",
        )

    async def _delete_role(self, slug: str, revision: int, event: ActionEvent[RedstoneSquid]) -> None:
        label = md_tr(t"access-view-deleted-internal-role = Deleted internal role **{slug}**.")
        await self._access.save(ROLE_DELETE, RoleDeletionValues(role_id=self._role_id), revision, label)
        await event.notice(label)


class _RoleRecipients(ui.Component[ComponentsV2Target, AppRequest]):
    """Assign one bot role to, or remove it from, several members and Discord roles at once."""

    _recipients: tuple[ui.entity.EntityRef, ...] = ui.state(())

    def __init__(self, roles: _RolesTab, role_id: int) -> None:
        self._roles = roles
        self._role_id = role_id

    @property
    def grants(self) -> Grants:
        return self._roles.grants

    @override
    def render(self) -> tuple[AppNode, ...]:
        role = self._roles.role(self._role_id)
        if role is None:
            return ()
        nodes: list[AppNode] = [
            ui.entity_picker(
                key="recipients",
                entity_type=ui.entity.EntityType.MENTIONABLE
                if self._roles.access.guild_id is not None
                else ui.entity.EntityType.USER,
                maximum=25,
                selection=self._recipients,
                on_change=self._select,
                placeholder=tr(t"access-recipients = Select members and Discord roles"),
            )
        ]
        if self._recipients:
            names = self._names()
            nodes.append(ui.note(Text.join(", ", names)))
            nodes.append(
                ui.form_trigger(
                    tr(t"access-apply-role = Apply role assignment"),
                    self._form(role, names),
                    key="apply-role",
                    on_submit=partial(self._apply, role, self._roles.revision, self._recipients),
                )
            )
        return tuple(nodes)

    async def _select(self, event: ui.EntityEvent) -> None:
        self._recipients = tuple(event.selected)

    def _names(self) -> tuple[ui.TextLike, ...]:
        guild = self._roles.access.guild
        names: list[ui.TextLike] = []
        for ref in self._recipients:
            if ref.kind is ui.entity.EntityKind.ROLE:
                role = guild.get_role(int(ref.id)) if guild else None
                names.append(role.name if role else mention(int(ref.id), kind="role"))
            else:
                user = guild.get_member(int(ref.id)) if guild else self._roles.access.bot.get_user(int(ref.id))
                names.append(user.display_name if user else mention(int(ref.id)))
        return tuple(names)

    def _form(self, role: PermissionRole, names: tuple[ui.TextLike, ...]) -> ui.forms.FormSpec[Request[Any, Any]]:
        fields = _AssignmentForm().spec()
        items = tuple(
            field for field in fields.items if not isinstance(field, ui.forms.FormField) or field.key != "slug"
        )
        if self._roles.access.guild_id is not None and PERM_GRANT_GLOBAL in self.grants:
            items += (_scope_field(),)
        name = role.name[:24]
        count = len(names)
        return replace(fields, title=tr(t"access-recipient-count = {name} · {count} recipients"), items=items)

    @requires_grant(ROLE_DEFINITION_MANAGE_GUILD, ROLE_DEFINITION_MANAGE, denied=_DENIED)
    async def _apply(
        self,
        role: PermissionRole,
        revision: int,
        recipients: tuple[ui.entity.EntityRef, ...],
        event: SubmitEvent[RedstoneSquid],
    ) -> None:
        guild = event.context.guild
        guild_id = self._roles.access.guild_id
        assert (guild.id if guild else None) == guild_id
        values: dict[tuple[int | None, int | None], AssignmentValues] = {}
        present = event.values["operation"] == "assign"
        for ref in recipients:
            member_id = int(ref.id)
            role_id = None
            account_id = None
            if ref.kind is ui.entity.EntityKind.ROLE:
                if guild is None or guild.get_role(member_id) is None:
                    await event.notice(
                        tr(
                            t"access-recipient-role-deleted = A selected role was deleted. Update the recipients and try again."
                        )
                    )
                    return
                role_id = member_id
            else:
                if guild is not None:
                    try:
                        await guild.fetch_member(member_id)
                    except discord.NotFound:
                        await event.notice(
                            tr(
                                t"access-recipient-left = A selected member left the server. Update the recipients and try again."
                            )
                        )
                        return
                account_id = await get_or_create_discord_account_id(
                    event.context.client.current_application().accounts, member_id
                )
            values[account_id, role_id] = AssignmentValues(
                role_id=role.id,
                present=present,
                account_id=account_id,
                discord_role_id=role_id,
                guild_id=guild_id,
                scope_guild_id=_scope(str(event.values.get("scope", "guild")), guild_id),
                reason=str(event.values.get("reason") or "") or None,
            )
        name, count = role.name, len(values)
        operation = "assign" if present else "unassign"
        label = tr(t"""
            access-role-applied = {{ {operation} ->
                [assign] Assigned {name} to {{ {count} ->
                    [one] 1 recipient
                   *[other] {count} recipients
                }}.
               *[unassign] Removed {name} from {{ {count} ->
                    [one] 1 recipient
                   *[other] {count} recipients
                }}.
            }}
            """)
        self._recipients = ()
        await self._roles.access.save(
            BULK_ASSIGNMENT_EDIT, AssignmentBatch(assignments=tuple(values.values())), revision, label
        )
        await event.notice(label)


class _AuditTab(ui.Component[ComponentsV2Target, AppRequest]):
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
        return (self._browser,) if self._allowed else (ui.note(_DENIED),)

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
        effect = _effect(row.effect) if row.effect is not None else tr(t"access-audit-grant = Grant")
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
        return self._accounts.get(row.actor_account_id or 0) or _audit_actor_fallback(row.actor_account_id)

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


class _ReferenceTab(ui.Component[ComponentsV2Target, AppRequest]):
    """Look up what a bot action does, for viewers who cannot inspect members."""

    _action: str | None = ui.state(None)

    def __init__(self, access: AccessScreen) -> None:
        self._access = access

    async def reload(self) -> None:
        """Nothing to load: the catalogue is static."""

    @override
    def render(self) -> AppContent:
        return (
            ui.actions(
                ui.action(tr(t"access-find = Find a bot action"), self._choose, key="find"),
                key="find-controls",
                overflow="menu",
            ),
            self._action and ui.note(CATALOGUE[self._action].description),
        )

    async def _choose(self, event: PressEvent[RedstoneSquid]) -> None:
        async def selected(_event: ActionEvent, item: Suggestion) -> None:
            self._action = item.value

        await pick(event, "permission_nodes", tr(t"access-find = Find a bot action"), selected)


def _privilege_summary(decision: Decision, guild: discord.Guild | None) -> ui.TextLike:
    action = CATALOGUE[decision.node].description
    rule = decision.decisive_rule
    if rule is None:
        source = (
            tr(t"access-source-owner = Bot owner")
            if decision.reason is Reason.OWNER
            else tr(t"access-source-default = Default")
        )
    else:
        kind, _, identity = rule.source.partition(":")
        source = {
            "role": tr(t"access-source-bot-role = Bot role {identity}"),
            "account": tr(t"access-source-member = Direct member rule"),
            "discord": tr(t"access-source-manage-server = Discord Manage Server"),
        }.get(kind, tr(t"access-source-discord-role = Discord role"))
        role_id = rule.via or (rule.source if kind == "discord-role" else "")
        if role_id.startswith("discord-role:") and guild is not None:
            discord_role = guild.get_role(int(role_id.split(":")[1]))
            if discord_role:
                source = Text.join(" · ", (source, discord_role.name))
    return md_tr(t"access-effective-source = {action} — {source}")


def _explanation(decision: Decision, role_only: bool) -> Text:
    rule = decision.decisive_rule
    if rule is None:
        if role_only:
            return tr(
                t"access-explain-no-role-rule = This Discord role contributes no rule for this action. Choose a member above to check their access."
            )
        if decision.reason is Reason.OWNER:
            return tr(t"access-explain-owner = Bot owners have access.")
        allowed = "yes" if decision.allowed else "no"
        return tr(t"""
            access-explain-default = {{ {allowed} ->
                [yes] Allowed by default.
               *[no] Denied by default.
            }}
            """)
    origin, _, identity = rule.source.partition(":")
    if origin == "role":
        source = tr(t"access-source-bot-role = Bot role {identity}")
    elif origin == "discord-role":
        source = mention(int(identity), kind="role")
    else:
        source = {
            "account": tr(t"access-source-member = Direct member rule"),
            "discord": tr(t"access-source-manage-server = Discord Manage Server"),
        }.get(origin, ui.plain(rule.source))
    if rule.via:
        via = mention(int(rule.via.split(":")[-1]), kind="role")
        source = tr(t"access-source-via = {source} through Discord role {via}")
    effect = _effect(rule.effect)
    pattern = rule.pattern.raw
    scope = (
        tr(t"access-view-this-server = This server") if rule.scope_guild_id else tr(t"access-all-servers = All servers")
    )
    return tr(t"access-explain-rule = {effect} · Deciding rule: {pattern} from {source} ({scope}).")


def _effect(effect: int) -> Text:
    value = effect_label(effect)
    return tr(t"""
        access-rule-effect = {{ {value} ->
            [allow] Allow
            [deny] Deny
            [forbid] Always deny
           *[other] Unknown effect
        }}
        """)


def _audit_actor_fallback(account_id: int | None) -> Text:
    if account_id is None:
        return tr(t"access-audit-system = System")
    return tr(t"access-audit-unknown-account = Unknown account")


def _without(form: ui.forms.FormSpec[Request[Any, Any]], *keys: str) -> ui.forms.FormSpec[Request[Any, Any]]:
    return replace(
        form,
        items=tuple(item for item in form.items if not isinstance(item, ui.forms.FormField) or item.key not in keys),
        prefill={key: value for key, value in form.prefill.items() if key not in keys},
    )


def _scope_field() -> ui.forms.ChoiceField[str]:
    return ui.forms.ChoiceField(
        key="scope",
        label=tr(t"access-view-scope = Where this applies"),
        default="guild",
        options=(
            ui.forms.ChoiceOption("guild", tr(t"access-view-this-server = This server"), "guild"),
            ui.forms.ChoiceOption("global", tr(t"access-view-everywhere = Everywhere"), "global"),
        ),
    )


def _scope(value: str, guild_id: int | None) -> int | None:
    return None if value == "global" else guild_id


def _subject_item_label(row: PermissionGrant | PermissionRoleAssignment) -> str:
    return row.pattern if isinstance(row, PermissionGrant) else row.role_slug


def _subject_item_detail(row: PermissionGrant | PermissionRoleAssignment, scope: ui.TextLike) -> ui.semantic.Fields:
    if isinstance(row, PermissionGrant):
        return ui.fields(
            ui.field(tr(t"access-view-effect = Effect"), _effect(row.effect)),
            ui.field(tr(t"access-view-pattern = Pattern"), row.pattern),
            ui.field(
                tr(t"access-view-scope = Where this applies"),
                scope,
            ),
            ui.field(tr(t"access-view-reason = Reason"), row.reason or "—"),
        )
    return ui.fields(
        ui.field(tr(t"access-view-internal-role = Internal role"), row.role_slug),
        ui.field(
            tr(t"access-view-scope = Where this applies"),
            scope,
        ),
    )


def _role_summary(role: PermissionRole) -> Text:
    name = ui.plain(role.name)
    if role.description:
        name += ui.plain(f" — {role.description}")
    rank = role.rank
    scope = (
        tr(t"access-all-servers = All servers")
        if role.guild_id is None
        else tr(t"access-view-this-server = This server")
    )
    kind = "built-in" if role.protected else "custom"
    return tr(t"""
        access-role-summary = {{ {kind} ->
            [built-in] {name} · rank {rank} · {scope} · built-in
           *[custom] {name} · rank {rank} · {scope}
        }}
        """)


def _role_detail(role: PermissionRole, roles: tuple[PermissionRole, ...]) -> ui.semantic.Fields:
    by_id = {item.id: item.slug for item in roles}
    return ui.fields(
        ui.field(tr(t"access-view-includes = Includes"), ", ".join(role.includes) or "—"),
        ui.field(tr(t"access-view-excludes = Excludes"), ", ".join(role.excludes) or "—"),
        ui.field(
            tr(t"access-view-composed-roles = Also grants these bot roles"),
            ", ".join(by_id[item] for item in role.includes_roles if item in by_id) or "—",
        ),
    )


_ROLE_ACTIONS = (
    ("include", tr(t"access-view-include-pattern = Include pattern")),
    ("exclude", tr(t"access-view-exclude-pattern = Exclude pattern")),
    ("remove-pattern", tr(t"access-view-remove-pattern = Remove pattern")),
    ("compose", tr(t"access-view-include-role = Include role")),
    ("decompose", tr(t"access-view-remove-included-role = Remove included role")),
    ("rank", tr(t"access-view-set-rank = Set rank")),
    ("delete", tr(t"access-view-delete-role = Delete role")),
)


class _RuleForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"access-view-change-direct-permission-rule = Change direct permission rule")

    operation = ui.forms.ChoiceField(
        label=tr(t"access-view-operation = What should change?"),
        options=(
            ui.forms.ChoiceOption("allow", tr(t"access-view-allow = Allow"), "allow"),
            ui.forms.ChoiceOption("deny", tr(t"access-view-deny = Deny"), "deny"),
            ui.forms.ChoiceOption(
                "forbid", tr(t"access-view-forbid = Always deny, even if another rule allows"), "forbid"
            ),
            ui.forms.ChoiceOption("revoke", tr(t"access-view-revoke = Remove this rule"), "revoke"),
        ),
    )
    pattern = ui.forms.TextField(label=tr(t"access-view-permission-pattern = Permission pattern"), maximum=200)
    reason = ui.forms.TextField(label=tr(t"access-view-reason = Reason"), required=False, maximum=500)


class _AssignmentForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"access-view-change-internal-role-assignment = Change internal role assignment")

    operation = ui.forms.ChoiceField(
        label=tr(t"access-view-operation = What should change?"),
        options=(
            ui.forms.ChoiceOption("assign", tr(t"access-view-assign = Assign"), "assign"),
            ui.forms.ChoiceOption("unassign", tr(t"access-view-unassign = Unassign"), "unassign"),
        ),
    )
    slug = ui.forms.TextField(label=tr(t"access-view-internal-role-slug = Internal role slug"), maximum=100)
    reason = ui.forms.TextField(label=tr(t"access-view-reason = Reason"), required=False, maximum=500)


class _CreateRoleForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"access-view-create-internal-role = Create a bot role")

    slug = ui.forms.TextField(
        label=tr(t"access-view-slug-override = Advanced: slug override"),
        description=tr(t"access-view-slug-help = Leave empty to generate a unique identifier from the display name."),
        required=False,
        maximum=32,
    )
    name = ui.forms.TextField(label=tr(t"access-view-display-name = Display name"), maximum=100)
    rank = ui.forms.IntField(
        label=tr(t"access-view-management-rank = Management rank"),
        description=tr(
            t"access-view-rank-help = Higher ranks can manage lower ranks. Rank controls who can manage this role."
        ),
        default=0,
        minimum=0,
        maximum=999,
    )
    scope = _scope_field()


class _RolePatternForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"access-custom-pattern = Advanced permission pattern")

    pattern = ui.forms.TextField(
        label=tr(t"access-view-permission-pattern = Permission pattern"),
        description=tr(
            t"access-custom-pattern-help = For example, build.*.view matches view permissions across build resources."
        ),
        maximum=200,
    )
    operation = ui.forms.ChoiceField(
        label=tr(t"access-view-operation = What should change?"),
        options=tuple(ui.forms.ChoiceOption(key, label, key) for key, label in _ROLE_ACTIONS[:3]),
    )
