"""Permission grants, roles, assignments, explanations and the audit log.

The website acts without a guild, so only global administrators can change
permissions here; core refuses guild delegates, who use `/access` in their server.
`guild_id` filters lists, and on writes it names the guild a rule applies in.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from litestar import Router, delete, get, patch, post
from litestar.di import Provide
from litestar.params import FromPath, FromQuery, JSONBody, QueryParameter
from msgspec import Meta
from pydantic import BaseModel, ConfigDict
from whenever import Instant

from squid.api.contract import DEVICE, SERVICE, WEB, WEB_WRITE, contract, transport_only
from squid.api.dependencies import Application, CurrentCaller, PermissionAdmin, get_permission_admin
from squid.api.errors import responses
from squid.api.idempotency import reserve_idempotent_before_request
from squid.api.pagination import CursorParam, OffsetParam, Page, PageSizeParam, resolve_selector
from squid.api.security import Caller, requires
from squid.api.v1.schemas.permissions import (
    AccountRef,
    AccountSubjectRequest,
    AssignChange,
    AssignmentDetail,
    AssignmentRequest,
    AuditEntryDetail,
    ChangePreviewDetail,
    ChangePreviewRequest,
    ChangeRequest,
    ChangesRequest,
    DecisionDetail,
    GrantChange,
    GrantDetail,
    GrantRequest,
    HolderDetail,
    PermissionDomainDetail,
    RevokeChange,
    RoleCreateRequest,
    RoleDeleteChange,
    RoleDetail,
    RoleIncludeChange,
    RolePatternChange,
    RolePatternRequest,
    RoleRankChange,
    RoleRankRequest,
    ServerDetail,
    SubjectDetail,
    SubjectNames,
    SubjectRequest,
    UnassignChange,
    audit_subject,
)
from squid.api.v1.schemas.settings import DiscordRoleDetail
from squid.api.validation import request_instant
from squid.core.errors import NotFoundError, ValidationError
from squid.core.pagination import ChronologicalSort
from squid.core.permissions.application.administration import PermissionAdministrationService, subject_of
from squid.core.permissions.application.changes import (
    AssignRole,
    DeleteRole,
    PermissionChange,
    RemoveGrant,
    SetGrant,
    SetRoleInclude,
    SetRolePattern,
    SetRoleRank,
    UnassignRole,
)
from squid.core.permissions.domain import CATALOGUE, Effect
from squid.core.permissions.domain.catalogue import (
    PERM_AUDIT_VIEW,
    PERM_GRANT_GUILD,
    PERM_NODE_VIEW,
    PERM_SUBJECT_INSPECT,
    ROLE_DEFINITION_MANAGE_GUILD,
)
from squid.core.permissions.domain.models import (
    AccountGrantSubject,
    AssignmentListSort,
    AuditFilters,
    ExternalRoleGrantSubject,
    GrantListSort,
    GrantSubject,
    GuildListFilters,
    PatternMode,
    PermissionSubjectFilters,
    RoleListSort,
)
from squid.core.permissions.models import PermissionGrant, PermissionRoleAssignment
from squid.core.snowflake import SNOWFLAKE_PATTERN
from squid.core.validation import FieldErrorCode, SimpleIssue

_READ = [WEB, DEVICE, SERVICE]
_WRITE = [WEB_WRITE, DEVICE, SERVICE]

AccountQuery = Annotated[UUID | None, QueryParameter(description="Only rows about this account.")]
DiscordRoleQuery = Annotated[
    str | None, QueryParameter(pattern=SNOWFLAKE_PATTERN, description="Only rows about this Discord role.")
]
GuildQuery = Annotated[
    str | None,
    QueryParameter(pattern=SNOWFLAKE_PATTERN, description="Only rows about this guild, or resolve in it."),
]
SnowflakeList = FromQuery[list[Annotated[str, Meta(pattern=SNOWFLAKE_PATTERN)]] | None]
_MODES = {"include": PatternMode.INCLUDE, "exclude": PatternMode.EXCLUDE, None: None}
_EFFECTS = {"allow": Effect.ALLOW, "deny": Effect.DENY, "forbid": Effect.FORBID}


class IncludedRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_id: int


@dataclass(frozen=True, slots=True)
class SubjectQuery:
    """The subject named by `account_id`, or by `guild_id` with `discord_role_id`."""

    account_id: int | None
    discord_role_id: int | None
    guild_id: int | None

    @classmethod
    async def filters(
        cls,
        application: Application,
        caller: Caller,
        account_ids: list[UUID] | None,
        role_ids: list[str] | None,
        guild_ids: list[str] | None,
    ) -> PermissionSubjectFilters:
        if account_ids and role_ids:
            msg = "account_id and discord_role_id cannot be combined"
            raise ValidationError(
                msg,
                issues=tuple(
                    SimpleIssue(field=f"/query/{key}", code=FieldErrorCode.INCOMPATIBLE_FIELDS)
                    for key in ("account_id", "discord_role_id")
                ),
            )
        accounts = await application.accounts.resolve_public_ids(tuple(dict.fromkeys(account_ids or ())))
        return PermissionSubjectFilters(accounts, tuple(map(int, role_ids or ())), tuple(map(int, guild_ids or ())))

    @classmethod
    async def read(
        cls,
        application: Application,
        caller: Caller,
        account_id: UUID | None,
        discord_role_id: str | None,
        guild_id: str | None,
    ) -> Self:
        filters = await cls.filters(
            application,
            caller,
            [account_id] if account_id is not None else None,
            [discord_role_id] if discord_role_id is not None else None,
            [guild_id] if guild_id is not None else None,
        )
        return cls(
            next(iter(filters.account_ids), None),
            next(iter(filters.discord_role_ids), None),
            next(iter(filters.guild_ids), None),
        )

    def subject(self) -> GrantSubject:
        if self.account_id is not None:
            return AccountGrantSubject(self.account_id)
        if self.discord_role_id is None or self.guild_id is None:
            msg = "Name an account, or a Discord role with its guild."
            raise ValidationError(msg, issues=(SimpleIssue(field="/query/account_id", code=FieldErrorCode.REQUIRED),))
        return ExternalRoleGrantSubject(guild_id=self.guild_id, discord_role_id=self.discord_role_id)


def _int(value: str | None) -> int | None:
    return None if value is None else int(value)


def _instant(value: datetime | None) -> Instant | None:
    return None if value is None else request_instant(value)


async def _subject(application: Application, caller: Caller, subject: SubjectRequest) -> GrantSubject:
    if isinstance(subject, AccountSubjectRequest):
        return AccountGrantSubject(await application.accounts.resolve_public_id(subject.account_id))
    return ExternalRoleGrantSubject(guild_id=int(subject.guild_id), discord_role_id=int(subject.discord_role_id))


async def _names(
    application: Application,
    subjects: Iterable[GrantSubject] = (),
    *,
    accounts: Iterable[int | None] = (),
    guilds: Iterable[int | None] = (),
) -> SubjectNames:
    named = tuple(subjects)
    account_ids = {id_ for id_ in (*accounts, *(subject.account_id for subject in named)) if id_ is not None}
    guild_ids = {id_ for id_ in (*guilds, *(subject.guild_id for subject in named)) if id_ is not None}
    public = await application.accounts.public_ids(account_ids)
    names = await application.accounts.staff_names(account_ids)
    return SubjectNames(
        {id_: AccountRef(account_id=public_id, name=names.get(id_)) for id_, public_id in public.items()},
        await application.settings.discord_guilds(guild_ids) if guild_ids else {},
    )


async def _row_names(
    application: Application, rows: Sequence[PermissionGrant | PermissionRoleAssignment]
) -> SubjectNames:
    return await _names(
        application,
        [subject_of(row) for row in rows],
        accounts=[row.granted_by_account_id for row in rows],
        guilds=[row.scope_guild_id for row in rows],
    )


async def _role(admin: PermissionAdministrationService, role_id: int) -> RoleDetail:
    found = next((access for access in await admin.role_access() if access.role.id == role_id), None)
    if found is None:
        msg = f"No permission role {role_id}."
        raise NotFoundError(msg, resource="permission_role")
    return RoleDetail.of(found)


async def _change(application: Application, caller: Caller, change: ChangeRequest) -> PermissionChange:
    match change:
        case GrantChange():
            return SetGrant(
                await _subject(application, caller, change.subject),
                change.pattern,
                _EFFECTS[change.effect],
                scope_guild_id=_int(change.scope_guild_id),
                expires_at=_instant(change.expires_at),
                reason=change.reason,
            )
        case RevokeChange():
            return RemoveGrant(
                await _subject(application, caller, change.subject), change.pattern, _int(change.scope_guild_id)
            )
        case AssignChange():
            return AssignRole(
                await _subject(application, caller, change.subject),
                change.role_id,
                scope_guild_id=_int(change.scope_guild_id),
                expires_at=_instant(change.expires_at),
                reason=change.reason,
            )
        case UnassignChange():
            return UnassignRole(
                await _subject(application, caller, change.subject), change.role_id, _int(change.scope_guild_id)
            )
        case RolePatternChange():
            return SetRolePattern(change.role_id, change.pattern, _MODES[change.mode])
        case RoleIncludeChange():
            return SetRoleInclude(change.role_id, change.other_role_id, included=change.included)
        case RoleRankChange():
            return SetRoleRank(change.role_id, change.rank)
        case RoleDeleteChange():
            return DeleteRole(change.role_id)


@get(
    "/nodes",
    responses=responses(401, 403),
    operation_id="permissions_nodes",
    security=_READ,
    opt=contract(cli=transport_only(), scopes=("perm.node.view",)),
    guards=[requires(PERM_NODE_VIEW)],
)
async def list_nodes() -> list[PermissionDomainDetail]:
    """List every grantable node, grouped by its first name segment."""
    return PermissionDomainDetail.catalogue(list(CATALOGUE.values()))


@get(
    "/grants",
    responses=responses(400, 401, 403, 404, 422),
    operation_id="permissions_grants_list",
    security=_READ,
    opt=contract(cli=transport_only(), scopes=("perm.subject.inspect",)),
    guards=[requires(PERM_SUBJECT_INSPECT)],
)
async def list_grants(
    admin: PermissionAdmin,
    application: Application,
    caller: CurrentCaller,
    account_id: FromQuery[list[UUID] | None] = None,
    discord_role_id: SnowflakeList = None,
    guild_id: SnowflakeList = None,
    page_size: PageSizeParam = 50,
    sort: FromQuery[GrantListSort] = GrantListSort.OLDEST,
    cursor: CursorParam = None,
    offset: OffsetParam = None,
) -> Page[GrantDetail]:
    """List stored grants, oldest first. Grants are granted and revoked, never edited."""
    query = await SubjectQuery.filters(application, caller, account_id, discord_role_id, guild_id)
    grants = await admin.rules_for(filters=query)
    page = sort.page(grants, selector=resolve_selector(offset=offset, cursor=cursor), page_size=page_size)
    names = await _row_names(application, page.items)
    return Page[GrantDetail].from_domain(page, lambda grant: GrantDetail.of(grant, names))


@post(
    "/grants",
    status_code=201,
    responses=responses(400, 401, 403, 404, 409, 422),
    operation_id="permissions_grants_create",
    before_request=reserve_idempotent_before_request,
    security=_WRITE,
    opt=contract(cli=transport_only(), scopes=("perm.grant.guild",)),
    guards=[requires(PERM_GRANT_GUILD)],
)
async def create_grant(
    data: JSONBody[GrantRequest], admin: PermissionAdmin, application: Application, caller: CurrentCaller
) -> GrantDetail:
    """Grant, deny or forbid a pattern, replacing any rule for the same subject, pattern and scope.

    Actors can grant only what they hold. Forbid is owner-only and needs a reason.
    """
    caller.require_account_id()
    subject = await _subject(application, caller, data.subject)
    scope = _int(data.scope_guild_id)
    await admin.grant(
        subject=subject,
        pattern=data.pattern,
        effect=_EFFECTS[data.effect],
        scope_guild_id=scope,
        expires_at=_instant(data.expires_at),
        reason=data.reason,
    )
    stored = next(
        grant
        for grant in await admin.rules_for(
            filters=PermissionSubjectFilters.for_subject(subject.account_id, subject.discord_role_id)
        )
        if grant.pattern == data.pattern and grant.scope_guild_id == scope
    )
    return GrantDetail.of(stored, await _row_names(application, (stored,)))


@delete(
    "/grants/{grant_id:int}",
    status_code=204,
    responses=responses(401, 403, 404, 409, 422),
    operation_id="permissions_grants_revoke",
    before_request=reserve_idempotent_before_request,
    security=_WRITE,
    opt=contract(cli=transport_only(), scopes=("perm.grant.guild",)),
    guards=[requires(PERM_GRANT_GUILD)],
)
async def revoke_grant(grant_id: FromPath[int], admin: PermissionAdmin, caller: CurrentCaller) -> None:
    """Revoke a grant. Removing the last direct holder of `perm.grant.global` answers 409."""
    caller.require_account_id()
    await admin.revoke_stored(grant_id)


@get(
    "/roles",
    responses=responses(400, 401, 403, 422),
    operation_id="permissions_roles_list",
    security=_READ,
    opt=contract(cli=transport_only(), scopes=("perm.subject.inspect",)),
    guards=[requires(PERM_SUBJECT_INSPECT)],
)
async def list_roles(
    admin: PermissionAdmin,
    caller: CurrentCaller,
    guild_id: SnowflakeList = None,
    page_size: PageSizeParam = 50,
    sort: FromQuery[RoleListSort] = RoleListSort.HIGHEST_RANK,
    cursor: CursorParam = None,
    offset: OffsetParam = None,
) -> Page[RoleDetail]:
    """List roles, highest rank first. Selecting guilds includes their roles and all global roles."""
    roles = {
        access.role.id: access
        for access in await admin.role_access(filters=GuildListFilters(tuple(map(int, guild_id or ()))))
    }
    return Page[RoleDetail].from_domain(
        sort.page(
            [access.role for access in roles.values()],
            selector=resolve_selector(offset=offset, cursor=cursor),
            page_size=page_size,
        ),
        lambda role: RoleDetail.of(roles[role.id]),
    )


@get(
    "/roles/{role_id:int}",
    responses=responses(401, 403, 404, 422),
    operation_id="permissions_roles_get",
    security=_READ,
    opt=contract(cli=transport_only(), scopes=("perm.subject.inspect",)),
    guards=[requires(PERM_SUBJECT_INSPECT)],
)
async def get_role(role_id: FromPath[int], admin: PermissionAdmin, caller: CurrentCaller) -> RoleDetail:
    return await _role(admin, role_id)


@post(
    "/roles",
    status_code=201,
    responses=responses(400, 401, 403, 409, 422),
    operation_id="permissions_roles_create",
    before_request=reserve_idempotent_before_request,
    security=_WRITE,
    opt=contract(cli=transport_only(), scopes=("role.definition.manage_guild",)),
    guards=[requires(ROLE_DEFINITION_MANAGE_GUILD)],
)
async def create_role(data: JSONBody[RoleCreateRequest], admin: PermissionAdmin, caller: CurrentCaller) -> RoleDetail:
    """Create an empty role below the actor's own rank; add patterns separately."""
    caller.require_account_id()
    role = await admin.create_role(
        slug=data.slug, name=data.name, description=data.description, guild_id=_int(data.guild_id), rank=data.rank
    )
    return await _role(admin, role.id)


@patch(
    "/roles/{role_id:int}",
    responses=responses(400, 401, 403, 404, 422),
    operation_id="permissions_roles_rank",
    before_request=reserve_idempotent_before_request,
    security=_WRITE,
    opt=contract(cli=transport_only(), scopes=("role.definition.manage_guild",)),
    guards=[requires(ROLE_DEFINITION_MANAGE_GUILD)],
)
async def set_role_rank(
    role_id: FromPath[int], data: JSONBody[RoleRankRequest], admin: PermissionAdmin, caller: CurrentCaller
) -> RoleDetail:
    """Change who may manage the role. Rank never changes which rule wins."""
    caller.require_account_id()
    await admin.set_rank(await admin.role_by_id(role_id), data.rank)
    return await _role(admin, role_id)


@delete(
    "/roles/{role_id:int}",
    status_code=204,
    responses=responses(401, 403, 404, 422),
    operation_id="permissions_roles_delete",
    before_request=reserve_idempotent_before_request,
    security=_WRITE,
    opt=contract(cli=transport_only(), scopes=("role.definition.manage_guild",)),
    guards=[requires(ROLE_DEFINITION_MANAGE_GUILD)],
)
async def delete_role(role_id: FromPath[int], admin: PermissionAdmin, caller: CurrentCaller) -> None:
    caller.require_account_id()
    await admin.delete_role(await admin.role_by_id(role_id))


@post(
    "/roles/{role_id:int}/patterns",
    status_code=200,
    responses=responses(400, 401, 403, 404, 422),
    operation_id="permissions_roles_add_pattern",
    before_request=reserve_idempotent_before_request,
    security=_WRITE,
    opt=contract(cli=transport_only(), scopes=("role.definition.manage_guild",)),
    guards=[requires(ROLE_DEFINITION_MANAGE_GUILD)],
)
async def add_role_pattern(
    role_id: FromPath[int], data: JSONBody[RolePatternRequest], admin: PermissionAdmin, caller: CurrentCaller
) -> RoleDetail:
    """Include or exclude a pattern. Including needs every node it reaches; excluding only narrows the role."""
    caller.require_account_id()
    mode = PatternMode.INCLUDE if data.mode == "include" else PatternMode.EXCLUDE
    role = await admin.role_by_id(role_id)
    await admin.add_pattern(role, data.pattern, mode=mode)
    return await _role(admin, role_id)


@delete(
    "/roles/{role_id:int}/patterns",
    status_code=200,
    responses=responses(400, 401, 403, 404, 422),
    operation_id="permissions_roles_remove_pattern",
    before_request=reserve_idempotent_before_request,
    security=_WRITE,
    opt=contract(cli=transport_only(), scopes=("role.definition.manage_guild",)),
    guards=[requires(ROLE_DEFINITION_MANAGE_GUILD)],
)
async def remove_role_pattern(
    role_id: FromPath[int],
    pattern: Annotated[str, QueryParameter(min_length=1, max_length=200)],
    admin: PermissionAdmin,
    caller: CurrentCaller,
) -> RoleDetail:
    """Remove an included or excluded pattern."""
    caller.require_account_id()
    await admin.remove_pattern(await admin.role_by_id(role_id), pattern)
    return await _role(admin, role_id)


@post(
    "/roles/{role_id:int}/includes",
    status_code=200,
    responses=responses(400, 401, 403, 404, 409, 422),
    operation_id="permissions_roles_add_include",
    before_request=reserve_idempotent_before_request,
    security=_WRITE,
    opt=contract(cli=transport_only(), scopes=("role.definition.manage_guild",)),
    guards=[requires(ROLE_DEFINITION_MANAGE_GUILD)],
)
async def add_role_include(
    role_id: FromPath[int], data: JSONBody[IncludedRoleRequest], admin: PermissionAdmin, caller: CurrentCaller
) -> RoleDetail:
    """Compose another role into this one. A cycle answers 409."""
    caller.require_account_id()
    role = await admin.role_by_id(role_id)
    included = await admin.role_by_id(data.role_id)
    await admin.add_include(role, included)
    return await _role(admin, role_id)


@delete(
    "/roles/{role_id:int}/includes/{included_id:int}",
    status_code=200,
    responses=responses(401, 403, 404, 422),
    operation_id="permissions_roles_remove_include",
    before_request=reserve_idempotent_before_request,
    security=_WRITE,
    opt=contract(cli=transport_only(), scopes=("role.definition.manage_guild",)),
    guards=[requires(ROLE_DEFINITION_MANAGE_GUILD)],
)
async def remove_role_include(
    role_id: FromPath[int], included_id: FromPath[int], admin: PermissionAdmin, caller: CurrentCaller
) -> RoleDetail:
    caller.require_account_id()
    role = await admin.role_by_id(role_id)
    included = await admin.role_by_id(included_id)
    await admin.remove_include(role, included)
    return await _role(admin, role_id)


@get(
    "/assignments",
    responses=responses(400, 401, 403, 404, 422),
    operation_id="permissions_assignments_list",
    security=_READ,
    opt=contract(cli=transport_only(), scopes=("perm.subject.inspect",)),
    guards=[requires(PERM_SUBJECT_INSPECT)],
)
async def list_assignments(
    admin: PermissionAdmin,
    application: Application,
    caller: CurrentCaller,
    account_id: FromQuery[list[UUID] | None] = None,
    discord_role_id: SnowflakeList = None,
    guild_id: SnowflakeList = None,
    page_size: PageSizeParam = 50,
    sort: FromQuery[AssignmentListSort] = AssignmentListSort.OLDEST,
    cursor: CursorParam = None,
    offset: OffsetParam = None,
) -> Page[AssignmentDetail]:
    """List role assignments, oldest first. A `guild_id` filter keeps every account assignment."""
    query = await SubjectQuery.filters(application, caller, account_id, discord_role_id, guild_id)
    assignments = await admin.assignments_for(filters=query)
    page = sort.page(assignments, selector=resolve_selector(offset=offset, cursor=cursor), page_size=page_size)
    names = await _row_names(application, page.items)
    return Page[AssignmentDetail].from_domain(page, lambda row: AssignmentDetail.of(row, names))


@post(
    "/assignments",
    status_code=201,
    responses=responses(400, 401, 403, 404, 409, 422),
    operation_id="permissions_assignments_create",
    before_request=reserve_idempotent_before_request,
    security=_WRITE,
    opt=contract(cli=transport_only(), scopes=("role.definition.manage_guild",)),
    guards=[requires(ROLE_DEFINITION_MANAGE_GUILD)],
)
async def create_assignment(
    data: JSONBody[AssignmentRequest], admin: PermissionAdmin, application: Application, caller: CurrentCaller
) -> AssignmentDetail:
    """Give a role below the actor's rank, and only if the actor holds everything it confers."""
    caller.require_account_id()
    subject = await _subject(application, caller, data.subject)
    role = await admin.role_by_id(data.role_id)
    scope = _int(data.scope_guild_id)
    await admin.assign(
        role, subject=subject, scope_guild_id=scope, expires_at=_instant(data.expires_at), reason=data.reason
    )
    stored = next(
        row
        for row in await admin.assignments_for(
            filters=PermissionSubjectFilters.for_subject(subject.account_id, subject.discord_role_id)
        )
        if row.role_id == role.id and row.scope_guild_id == scope
    )
    return AssignmentDetail.of(stored, await _row_names(application, (stored,)))


@delete(
    "/assignments/{assignment_id:int}",
    status_code=204,
    responses=responses(401, 403, 404, 409, 422),
    operation_id="permissions_assignments_delete",
    before_request=reserve_idempotent_before_request,
    security=_WRITE,
    opt=contract(cli=transport_only(), scopes=("role.definition.manage_guild",)),
    guards=[requires(ROLE_DEFINITION_MANAGE_GUILD)],
)
async def delete_assignment(assignment_id: FromPath[int], admin: PermissionAdmin, caller: CurrentCaller) -> None:
    """Take a role back. The owner role cannot be unassigned."""
    caller.require_account_id()
    await admin.unassign_stored(assignment_id)


@get(
    "/explain",
    responses=responses(400, 401, 403, 404, 422, 503),
    operation_id="permissions_explain",
    security=_READ,
    opt=contract(cli=transport_only(), scopes=("perm.subject.inspect",)),
    guards=[requires(PERM_SUBJECT_INSPECT)],
)
async def explain(
    admin: PermissionAdmin,
    application: Application,
    caller: CurrentCaller,
    account_id: AccountQuery = None,
    discord_role_id: DiscordRoleQuery = None,
    guild_id: GuildQuery = None,
    node: Annotated[list[str] | None, QueryParameter(description="Explain only these nodes.")] = None,
) -> list[DecisionDetail]:
    """Explain why a subject is allowed or denied each node.

    Name an account, or a Discord role with its `guild_id`. With `guild_id`, an
    account's member roles in that guild count too, which needs Discord. Callers
    without global authority see only guild-scoped nodes.
    """
    query = await SubjectQuery.read(application, caller, account_id, discord_role_id, guild_id)
    decisions = await admin.explain(query.subject(), guild_id=query.guild_id, nodes=tuple(node or ()))
    return [DecisionDetail.of(decision) for decision in decisions]


@get(
    "/audit",
    responses=responses(400, 401, 403, 422),
    operation_id="permissions_audit",
    security=_READ,
    opt=contract(cli=transport_only(), scopes=("perm.audit.view",)),
    guards=[requires(PERM_AUDIT_VIEW)],
)
async def list_audit(
    admin: PermissionAdmin,
    application: Application,
    caller: CurrentCaller,
    account_id: AccountQuery = None,
    discord_role_id: DiscordRoleQuery = None,
    role_id: Annotated[int | None, QueryParameter(description="Only changes to this role or who has it.")] = None,
    guild_id: SnowflakeList = None,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.NEWEST,
    cursor: CursorParam = None,
) -> Page[AuditEntryDetail]:
    """List permission changes newest first. Anchors keep a reader's place while changes arrive."""
    page = await admin.audit_page(
        filters=AuditFilters(
            tuple(map(int, guild_id or ())),
            account_id=None if account_id is None else await application.accounts.resolve_public_id(account_id),
            discord_role_id=_int(discord_role_id),
            role_id=role_id,
        ),
        selector=resolve_selector(offset=offset, cursor=cursor, sort=sort),
        page_size=page_size,
    )
    names = await _names(
        application,
        [subject for entry in page.items if (subject := audit_subject(entry)) is not None],
        accounts=[entry.actor_account_id for entry in page.items],
        guilds=[entry.scope_guild_id for entry in page.items],
    )
    return Page[AuditEntryDetail].from_domain(page, lambda entry: AuditEntryDetail.of(entry, names))


@get(
    "/subject",
    responses=responses(400, 401, 403, 404, 422),
    operation_id="permissions_subject",
    security=_READ,
    opt=contract(cli=transport_only(), scopes=("perm.subject.inspect",)),
    guards=[requires(PERM_SUBJECT_INSPECT)],
)
async def get_subject(
    application: Application,
    caller: CurrentCaller,
    account_id: AccountQuery = None,
    discord_role_id: DiscordRoleQuery = None,
    guild_id: GuildQuery = None,
) -> SubjectDetail:
    """Name one account, or one Discord role with its guild, whether or not it has any access."""
    query = await SubjectQuery.read(application, caller, account_id, discord_role_id, guild_id)
    subject = query.subject()
    return (await _names(application, (subject,))).subject(subject)


@get(
    "/holders",
    responses=responses(400, 401, 403, 404, 422),
    operation_id="permissions_holders",
    security=_READ,
    opt=contract(cli=transport_only(), scopes=("perm.subject.inspect",)),
    guards=[requires(PERM_SUBJECT_INSPECT)],
)
async def list_holders(
    node: Annotated[str, QueryParameter(min_length=1, max_length=200)],
    admin: PermissionAdmin,
    application: Application,
    caller: CurrentCaller,
) -> list[HolderDetail]:
    """List who a stored rule or role allows or denies one permission.

    Members who hold it only through a Discord role are not listed; the Discord role is.
    """
    holders = await admin.holders(node)
    names = await _names(
        application,
        [context.subject for context, _decision in holders],
        guilds=[context.guild_id for context, _decision in holders],
    )
    return [
        HolderDetail(
            subject=names.subject(context.subject),
            guild_id=context.guild_id,
            guild_name=names.guild(context.guild_id),
            decision=DecisionDetail.of(decision),
        )
        for context, decision in holders
    ]


@get(
    "/servers",
    responses=responses(401, 403),
    operation_id="permissions_servers",
    security=_READ,
    opt=contract(cli=transport_only(), scopes=("perm.subject.inspect",)),
    guards=[requires(PERM_SUBJECT_INSPECT)],
)
async def list_servers(admin: PermissionAdmin, application: Application, caller: CurrentCaller) -> list[ServerDetail]:
    """List the home server first, then other servers that stored rules concern."""
    home = application.settings.owner_guild_id
    rows = (
        *await admin.rules_for(filters=PermissionSubjectFilters()),
        *await admin.assignments_for(filters=PermissionSubjectFilters()),
    )
    others = {id_ for row in rows for id_ in (row.subject_guild_id, row.scope_guild_id)} - {None, home}
    ids = [id_ for id_ in (home, *sorted(id_ for id_ in others if id_ is not None)) if id_ is not None]
    guilds = await application.settings.discord_guilds(ids)
    return [
        ServerDetail(
            guild_id=id_,
            name=guild.name if (guild := guilds.get(id_)) else None,
            home=id_ == home,
            # Everyone holds the role that shares the server's ID.
            roles=DiscordRoleDetail.listing([role for role in guild.roles if role.id != id_] if guild else ()),
        )
        for id_ in ids
    ]


@post(
    "/changes/preview",
    status_code=200,
    responses=responses(400, 401, 403, 404, 409, 422),
    operation_id="permissions_changes_preview",
    security=_WRITE,
    opt=contract(cli=transport_only(), scopes=("perm.subject.inspect",)),
    guards=[requires(PERM_SUBJECT_INSPECT)],
)
async def preview_changes(
    data: JSONBody[ChangePreviewRequest], admin: PermissionAdmin, application: Application, caller: CurrentCaller
) -> ChangePreviewDetail:
    """Say who would gain and lose what, saving nothing. A change the caller may not make is refused as if saved."""
    caller.require_account_id()
    changes = [await _change(application, caller, change) for change in data.changes]
    preview = await admin.preview(changes, guild_id=_int(data.guild_id))
    names = await _names(application, preview.subjects, guilds=[effect.context.guild_id for effect in preview.effects])
    return ChangePreviewDetail.of(preview, names)


@post(
    "/changes",
    status_code=204,
    responses=responses(400, 401, 403, 404, 409, 422),
    operation_id="permissions_changes_apply",
    before_request=reserve_idempotent_before_request,
    security=_WRITE,
    opt=contract(cli=transport_only(), scopes=("perm.subject.inspect",)),
    guards=[requires(PERM_SUBJECT_INSPECT)],
)
async def apply_changes(
    data: JSONBody[ChangesRequest], admin: PermissionAdmin, application: Application, caller: CurrentCaller
) -> None:
    """Save every change or none. Answers 409 when permissions changed since the preview."""
    caller.require_account_id()
    await admin.apply([await _change(application, caller, change) for change in data.changes], revision=data.revision)


router = Router(
    dependencies={"admin": Provide(get_permission_admin, sync_to_thread=False)},
    opt={"x-squid-private-response": True},
    path="/permissions",
    tags=["permissions"],
    route_handlers=[
        list_nodes,
        list_grants,
        create_grant,
        revoke_grant,
        list_roles,
        get_role,
        create_role,
        set_role_rank,
        delete_role,
        add_role_pattern,
        remove_role_pattern,
        add_role_include,
        remove_role_include,
        list_assignments,
        create_assignment,
        delete_assignment,
        explain,
        list_audit,
        get_subject,
        list_holders,
        list_servers,
        preview_changes,
        apply_changes,
    ],
)
