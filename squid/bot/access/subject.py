"""Inspect one member or Discord role, and change its rules and bot roles."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any, override

import discord

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.access.shared import (
    ALL_SERVERS,
    DENIED,
    ROLE_GRANTS,
    RULE_GRANTS,
    AssignmentForm,
    effect_text,
    scope_guild,
    unknown_author,
    without_fields,
)
from squid.bot.app import RedstoneSquid
from squid.bot.lookup import pick
from squid.bot.routes import AppContent, AppNode, AppRequest
from squid.bot.ui import tr
from squid.bot.utils.accounts import get_or_create_discord_account_id
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.actors import UserActor
from squid.core.permissions.application.administration import PermissionAdministrationService
from squid.core.permissions.application.edits import (
    ASSIGNMENT_EDIT,
    GRANT_EDIT,
    PERMISSION_GRAPH,
    AssignmentValues,
    GrantValues,
)
from squid.core.permissions.domain import CATALOGUE, Decision, Effect, Reason
from squid.core.permissions.domain.catalogue import (
    PERM_GRANT_GLOBAL,
    PERM_GRANT_GUILD,
    PERM_SUBJECT_INSPECT,
    ROLE_DEFINITION_MANAGE,
    ROLE_DEFINITION_MANAGE_GUILD,
)
from squid.core.permissions.domain.models import NodeScope, PermissionSubjectFilters, RolePermissionSubject
from squid.core.permissions.models import PermissionGrant, PermissionRole, PermissionRoleAssignment
from squid.core.suggestions.domain import Suggestion
from squid_i18n import Text, md_tr, mention
from squid_ui.ext.discord import ActionEvent, PressEvent, Request
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.access.screen import AccessScreen

_CHANGES = {
    "allow": tr(t"access-ui-allow-action = Allow action"),
    "deny": tr(t"access-ui-deny-action = Deny action"),
    "forbid": tr(t"access-ui-always-deny-action = Always deny action"),
    "revoke": tr(t"access-ui-remove-rule = Remove rule"),
    "assign": tr(t"access-ui-assign-role = Assign role"),
    "unassign": tr(t"access-ui-remove-role = Remove role"),
}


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


@dataclass(frozen=True, slots=True, kw_only=True)
class Subject:
    """The member or Discord role whose access is shown."""

    account_id: int | None
    discord_role_id: int | None
    label: ui.TextLike
    member_id: int | None


type _DirectRow = PermissionGrant | PermissionRoleAssignment


@dataclass(frozen=True, slots=True, kw_only=True)
class AccessReport:
    """What a subject may do and why, at one revision of the permission rules."""

    revision: int
    inspected: bool = True
    """False when the viewer may change this subject's access but not inspect it."""
    problem: ui.TextLike | None = None
    """Why the subject could not be inspected, such as having left the server."""
    decisions: tuple[Decision, ...] = ()
    allowed: tuple[Decision, ...] = ()
    direct: tuple[_DirectRow, ...] = ()
    authors: Mapping[int, ui.TextLike] = field(default_factory=dict)


class SubjectAccess(ui.Reactive):
    """Load and list one subject's access. Choosing another subject makes a new one."""

    def __init__(self, access: AccessScreen, subject: Subject) -> None:
        self._access = access
        self.subject = subject
        self.privileges = widgets.Browser[Decision, ComponentsV2Target, AppRequest](
            lambda: self.report.latest_value.allowed,
            key="privileges",
            identity=lambda d: d.node,
            label=lambda d: CATALOGUE[d.node].description,
            summary=lambda d: _privilege_summary(d, access.guild),
            detail=lambda d: ui.paragraph(_explanation(d, self.role_only)),
            pagination=ui.pages.auto(size=5),
            empty=tr(t"access-effective-empty = No allowed actions in your inspection scope."),
        )
        self.direct = widgets.Browser[_DirectRow, ComponentsV2Target, AppRequest](
            lambda: self.report.latest_value.direct,
            key="subject-access",
            identity=lambda row: f"{type(row).__name__}:{row.id}",
            label=_subject_item_label,
            summary=self._direct_summary,
            detail=lambda row: _subject_item_detail(row, access.scope_name(row.scope_guild_id)),
            pagination=ui.pages.auto(size=4),
            title=tr(t"access-view-rules-and-assignments = Direct rules and assigned bot roles"),
        )

    @property
    def role_only(self) -> bool:
        return self.subject.discord_role_id is not None

    def _direct_summary(self, row: _DirectRow) -> Text:
        name = _subject_item_label(row)
        effect = (
            effect_text(row.effect)
            if isinstance(row, PermissionGrant)
            else tr(t"access-assigned-role = Assigned bot role")
        )
        where = self._access.scope_name(row.scope_guild_id)
        author = self.report.latest_value.authors.get(
            row.granted_by_account_id or 0, unknown_author(row.granted_by_account_id)
        )
        return tr(t"access-subject-rule-summary = {name} · {effect} · {where} · by {author}")

    @ui.resource
    async def report(self) -> AccessReport:
        access = self._access
        viewer = await access.actor()
        admin = access.bot.application_for(viewer).permission_admin
        revision = await admin.revision()
        if PERM_SUBJECT_INSPECT not in access.grants or not await access.grants.allows(PERM_SUBJECT_INSPECT):
            return AccessReport(revision=revision, inspected=False)
        return await self._inspect(admin, viewer.linked_account_id, revision)

    async def _inspect(
        self, admin: PermissionAdministrationService, viewer_account_id: int | None, revision: int
    ) -> AccessReport:
        """Load the subject's effective privileges, direct rules and bot roles."""
        access, subject = self._access, self.subject
        guild = access.guild
        if guild is None and access.guild_id is not None:
            problem = tr(t"access-ui-this-server-is-unavailable = This server is unavailable.")
            return AccessReport(revision=revision, problem=problem)
        actor: UserActor | RolePermissionSubject
        if guild is None:
            assert subject.member_id is not None
            user = await access.bot.fetch_user(subject.member_id)
            actor = await access.bot.actors.resolve(user, account_id=subject.account_id)
        elif subject.discord_role_id is not None:
            if guild.get_role(subject.discord_role_id) is None:
                problem = tr(t"access-ui-that-discord-role-has-been-deleted = That Discord role has been deleted.")
                return AccessReport(revision=revision, problem=problem)
            actor = RolePermissionSubject(guild_id=guild.id, discord_role_ids=frozenset({subject.discord_role_id}))
        else:
            assert subject.member_id is not None
            try:
                member = await guild.fetch_member(subject.member_id)
            except discord.NotFound:
                problem = tr(t"access-ui-this-member-has-left-the-server = This member has left the server.")
                return AccessReport(revision=revision, problem=problem)
            actor = await access.bot.actors.resolve(member, account_id=subject.account_id)
        global_admin = await access.grants.allows(PERM_GRANT_GLOBAL, ROLE_DEFINITION_MANAGE)
        visible = tuple(n.name for n in CATALOGUE.values() if global_admin or n.scope is NodeScope.GUILD)
        decisions = (await access.bot.current_application().permissions.check(actor, *visible)).decisions
        allowed = tuple(d for d in decisions if d.allowed and (not self.role_only or d.decisive_rule))
        target = PermissionSubjectFilters.for_subject(subject.account_id, subject.discord_role_id)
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
        return AccessReport(
            revision=revision,
            decisions=decisions,
            allowed=allowed,
            direct=(*rules, *assignments),
            authors=authors,
        )


class SubjectTab(ui.Component[ComponentsV2Target, AppRequest]):
    """Inspect one member or Discord role, and change its rules and bot roles."""

    _shown: SubjectAccess | None = ui.state(None, opaque=True)
    """The chosen subject, or `None` until the viewer picks one."""
    _scope_key: str = ui.state("guild")
    _selected_pattern: tuple[str, int] | None = ui.state(None)
    _selected_role: tuple[PermissionRole, int] | None = ui.state(None)
    _action: str | None = ui.state(None)

    def __init__(self, access: AccessScreen, subject: Subject | None) -> None:
        self._access = access
        # Where this tab sits, recorded at render for the Back steps its handlers open.
        self._scope: widgets.navigation.Scope = ()
        self._shown = None if subject is None else SubjectAccess(access, subject)

    @property
    def grants(self) -> Grants:
        return self._access.grants

    @property
    def _chosen(self) -> SubjectAccess:
        assert self._shown is not None, "these controls appear once a subject is chosen"
        return self._shown

    async def reload(self) -> object:
        return None if self._shown is None else await self._shown.report.reload()

    @override
    def render(self) -> AppContent:
        self._scope = ui.use(widgets.navigation.scope, default=())
        if self._shown is None:
            prompt = tr(
                t"access-ui-select-the-member-or-discord-role-whose-access-you-want-to-manage = Select the member or Discord role whose access you want to manage."
            )
            return (*self._target_controls(), ui.note(prompt))
        return (*self._target_controls(), self._shown.report.render(self._report))

    def _report(self, report: AccessReport) -> AppNode:
        return ui.stack(
            *(self._inspection(report) if report.inspected else ()),
            *self._subject_forms(report.revision),
            not self._access.may_grant
            and PERM_SUBJECT_INSPECT in self.grants
            and ui.actions(
                ui.action(tr(t"access-find = Find a bot action"), self._choose_permission, key="action"),
                key="find-action",
                overflow="menu",
            ),
        )

    def _inspection(self, report: AccessReport) -> AppContent:
        if report.problem is not None:
            return (ui.note(report.problem),)
        shown = self._chosen
        server = self._access.guild_name
        count = len(report.allowed)
        selected = next((d for d in report.decisions if d.node == self._action), None)
        return (
            ui.heading(tr(t"access-effective-title = Effective privileges in {server} ({count})")).keep_with_next(),
            shown.privileges,
            shown.direct
            if report.direct
            else ui.note(tr(t"access-direct-empty = No directly assigned permissions or bot roles.")),
            selected is not None and ui.paragraph(_explanation(selected, shown.role_only)),
        )

    @property
    def _scope_id(self) -> int | None:
        return scope_guild(self._scope_key, self._access.guild_id)

    def _target_controls(self) -> AppContent:
        chosen = self._shown is not None
        subject = self._shown.subject.label if self._shown is not None else ""
        server = self._access.guild_name if self._scope_id is not None else ALL_SERVERS
        in_guild = self._access.guild_id is not None
        return (
            ui.heading(
                md_tr(t"access-target = {subject} in {server}") if chosen else tr(t"access-who = Whose access?")
            ),
            ui.entity_picker(
                key="access-target",
                entity_type=ui.entity.EntityType.MENTIONABLE if in_guild else ui.entity.EntityType.USER,
                on_change=self._change_subject,
                placeholder=tr(t"access-change-subject = Change member or Discord role")
                if chosen
                else tr(t"access-target-picker = Choose a member or Discord role"),
            ),
            chosen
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
            subject = Subject(account_id=None, discord_role_id=role.id, label=role.name, member_id=None)
        else:
            account = await get_or_create_discord_account_id(
                event.context.client.current_application().accounts, target.id
            )
            subject = Subject(account_id=account, discord_role_id=None, label=mention(target.id), member_id=target.id)
        if (previous := self._shown) is not None:
            for browser in (previous.privileges, previous.direct):
                self._access.navigation.leave(browser)
        self._shown = SubjectAccess(self._access, subject)
        await self._reset_selection()

    async def _change_scope(self, event: ui.ChoiceEvent) -> None:
        self._scope_key = event.selected[0]
        await self._reset_selection()

    async def _reset_selection(self) -> None:
        access = self._access
        access.confirmation.pending = None
        self._action = None
        self._selected_role = None
        self._selected_pattern = None
        access.navigation.leave(self)
        access.edits.forget((PERMISSION_GRAPH.identity,))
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
        subject = self._chosen.subject
        return AccessTarget(
            account_id=subject.account_id,
            discord_role_id=subject.discord_role_id,
            scope_guild_id=self._scope_id,
            subject=subject.label,
            member_id=subject.member_id,
            revision=revision,
        )

    def _subject_forms(self, current: int) -> tuple[AppNode, ...]:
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
                    on_submit=partial(self._change_rule, target=self._access_target(current)),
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
                        without_fields(_RuleForm().spec(), "pattern"),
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
                        AssignmentForm().spec(),
                        key="assignment",
                        on_submit=partial(self._change_assignment, target=self._access_target(revision), role=role),
                    ),
                )
            )
        return tuple(nodes)

    async def _choose_permission(self, event: PressEvent[RedstoneSquid]) -> None:
        revision = self._chosen.report.latest_value.revision

        async def selected(_event: ActionEvent, item: Suggestion) -> None:
            self._action = item.value
            self._selected_role = None
            self._selected_pattern = (item.value, revision)
            self._entered()
            await self.reload()

        await pick(event, "permission_nodes", tr(t"access-find = Find a bot action"), selected)

    async def _choose_role(self, event: PressEvent[RedstoneSquid]) -> None:
        revision = self._chosen.report.latest_value.revision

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

    @requires_grant(PERM_GRANT_GUILD, PERM_GRANT_GLOBAL, denied=DENIED)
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

    @requires_grant(ROLE_DEFINITION_MANAGE_GUILD, ROLE_DEFINITION_MANAGE, denied=DENIED)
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
            requires=RULE_GRANTS if rule else ROLE_GRANTS,
            denied=DENIED,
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
    effect = effect_text(rule.effect)
    pattern = rule.pattern.raw
    scope = (
        tr(t"access-view-this-server = This server") if rule.scope_guild_id else tr(t"access-all-servers = All servers")
    )
    return tr(t"access-explain-rule = {effect} · Deciding rule: {pattern} from {source} ({scope}).")


def _subject_item_label(row: PermissionGrant | PermissionRoleAssignment) -> str:
    return row.pattern if isinstance(row, PermissionGrant) else row.role_slug


def _subject_item_detail(row: PermissionGrant | PermissionRoleAssignment, scope: ui.TextLike) -> ui.semantic.Fields:
    if isinstance(row, PermissionGrant):
        return ui.fields(
            ui.field(tr(t"access-view-effect = Effect"), effect_text(row.effect)),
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
