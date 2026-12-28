"""Create, edit, compose and assign bot roles."""

import re
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.access.shared import DENIED, ROLE_GRANTS, AssignmentForm, scope_field, scope_guild, without_fields
from squid.bot.app import RedstoneSquid
from squid.bot.lookup import pick
from squid.bot.routes import AppNode, AppRequest
from squid.bot.ui import tr
from squid.bot.utils.accounts import get_or_create_discord_account_id
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.permissions.application.administration import PermissionAdministrationService
from squid.core.permissions.application.edits import (
    BULK_ASSIGNMENT_EDIT,
    INCLUDE_EDIT,
    PATTERN_EDIT,
    RANK_EDIT,
    ROLE_CREATE,
    ROLE_DELETE,
    AssignmentBatch,
    AssignmentValues,
    IncludeValues,
    PatternValues,
    RankValues,
    RoleDeletionValues,
    RolePresenceValues,
)
from squid.core.permissions.domain import CATALOGUE
from squid.core.permissions.domain.catalogue import (
    PERM_GRANT_GLOBAL,
    ROLE_DEFINITION_MANAGE,
    ROLE_DEFINITION_MANAGE_GUILD,
)
from squid.core.permissions.domain.models import MAX_ROLE_RANK, GuildListFilters, PatternMode, PermissionNode
from squid.core.permissions.models import PermissionRole
from squid.core.suggestions.domain import Suggestion
from squid_i18n import Text, md_tr, mention
from squid_ui.ext.discord import ActionEvent, PressEvent, Request, SubmitEvent
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.access.screen import AccessScreen

_ROLE_ACTIONS = (
    ("include", tr(t"access-view-include-pattern = Include pattern")),
    ("exclude", tr(t"access-view-exclude-pattern = Exclude pattern")),
    ("remove-pattern", tr(t"access-view-remove-pattern = Remove pattern")),
    ("compose", tr(t"access-view-include-role = Include role")),
    ("decompose", tr(t"access-view-remove-included-role = Remove included role")),
    ("rank", tr(t"access-view-set-rank = Set rank")),
    ("delete", tr(t"access-view-delete-role = Delete role")),
)


class RolesTab(ui.Component[ComponentsV2Target, AppRequest]):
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
        revision = await admin.revision()
        rank = (await admin.resolve_actor()).require_permission_rank()
        roles = await self.access.roles_in_guild(admin)
        # A failed reload keeps the old roles on screen. Keep their revision too, or a save
        # would pass its conflict check and overwrite a change the viewer never saw.
        self.revision, self.rank, self.roles = revision, rank, roles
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
        return without_fields(form, "scope")

    @requires_grant(ROLE_DEFINITION_MANAGE_GUILD, ROLE_DEFINITION_MANAGE, denied=DENIED)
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
                role.slug
                for role in await admin.roles(filters=GuildListFilters.for_guild(scope_guild(scope, guild_id)))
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
                guild_id=scope_guild(scope, guild_id),
            ),
            revision,
            label,
        )
        await event.notice(label)


class _RoleWorkspace(ui.Component[ComponentsV2Target, AppRequest]):
    """One bot role's settings, granted actions and recipients, from the roles tab's latest list."""

    def __init__(self, roles: RolesTab, role_id: int) -> None:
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
                                maximum=MAX_ROLE_RANK,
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

    @requires_grant(ROLE_DEFINITION_MANAGE_GUILD, ROLE_DEFINITION_MANAGE, denied=DENIED)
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

    @requires_grant(ROLE_DEFINITION_MANAGE_GUILD, ROLE_DEFINITION_MANAGE, denied=DENIED)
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
            if not await self.grants.confirm(source, *ROLE_GRANTS, denied=DENIED):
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
            requires=ROLE_GRANTS,
            denied=DENIED,
            key="delete-role",
        )

    async def _delete_role(self, slug: str, revision: int, _event: ActionEvent[RedstoneSquid]) -> None:
        label = md_tr(t"access-view-deleted-internal-role = Deleted internal role **{slug}**.")
        await self._access.save(ROLE_DELETE, RoleDeletionValues(role_id=self._role_id), revision, label)


class _RoleRecipients(ui.Component[ComponentsV2Target, AppRequest]):
    """Assign one bot role to, or remove it from, several members and Discord roles at once."""

    _recipients: tuple[ui.entity.EntityRef, ...] = ui.state(())

    def __init__(self, roles: RolesTab, role_id: int) -> None:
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
                names.append(mention(int(ref.id)))
        return tuple(names)

    def _form(self, role: PermissionRole, names: tuple[ui.TextLike, ...]) -> ui.forms.FormSpec[Request[Any, Any]]:
        fields = AssignmentForm().spec()
        items = tuple(fields.items)
        if self._roles.access.guild_id is not None and PERM_GRANT_GLOBAL in self.grants:
            items += (scope_field(),)
        name = role.name[:24]
        count = len(names)
        return replace(fields, title=tr(t"access-recipient-count = {name} · {count} recipients"), items=items)

    @requires_grant(ROLE_DEFINITION_MANAGE_GUILD, ROLE_DEFINITION_MANAGE, denied=DENIED)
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
        client = event.context.client
        user_ids = [int(ref.id) for ref in recipients if ref.kind is not ui.entity.EntityKind.ROLE]
        # Check everyone before creating accounts for the people who have none.
        if guild is not None and None in (await client.members.resolve(guild, user_ids)).values():
            await event.notice(
                tr(t"access-recipient-left = A selected member left the server. Update the recipients and try again.")
            )
            return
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
                account_id = await get_or_create_discord_account_id(client.current_application().accounts, member_id)
            values[account_id, role_id] = AssignmentValues(
                role_id=role.id,
                present=present,
                account_id=account_id,
                discord_role_id=role_id,
                guild_id=guild_id,
                scope_guild_id=scope_guild(str(event.values.get("scope", "guild")), guild_id),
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
        maximum=MAX_ROLE_RANK,
    )
    scope = scope_field()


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
