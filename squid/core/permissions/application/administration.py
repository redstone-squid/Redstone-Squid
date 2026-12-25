"""Create and change the permission grants and roles managed by `/perm` and `/role`.

A direct grant attaches an allow, deny, or forbid pattern to an account or Discord
role. A permission role bundles patterns and can be assigned to either kind of
subject. The actor is the person making the change, who may differ from its subject.

Two checks protect these changes. Authority limits actors to granting capabilities
they already hold. Management rank limits which permission roles they may edit:
equally privileged administrators cannot edit each other's roles just because
they hold the same capabilities. Protected built-in roles additionally reserve
structural changes for the bot owner.

Management rank does not affect permission resolution. Reordering roles therefore
cannot silently change which permission rule wins.
"""

from collections import defaultdict
from collections.abc import AsyncGenerator, Callable, Iterable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from functools import partial
from typing import Protocol

from whenever import Instant

from squid.core.actors import Actor, UserActor
from squid.core.errors import AuthorizationError, ConflictError, NotFoundError, ServiceUnavailableError, ValidationError
from squid.core.i18n import tr
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.application.changes import (
    AccessEffect,
    ChangePreview,
    PermissionChange,
    SubjectContext,
    roles_reaching,
)
from squid.core.permissions.application.ports import AuditEntry, PermissionAdminUnitOfWork, PermissionSubject
from squid.core.permissions.application.roles import PermissionRuleSnapshot
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain import (
    CATALOGUE,
    BuiltinRoleKeys,
    Catalogue,
    Decision,
    Effect,
    InvalidPatternError,
    NodeScope,
    Pattern,
    RoleGraph,
    RoleGraphError,
    expand_role,
)
from squid.core.permissions.domain.catalogue import (
    PERM_GRANT_GLOBAL,
    PERM_GRANT_GUILD,
    PERM_SUBJECT_INSPECT,
    ROLE_DEFINITION_MANAGE,
    ROLE_DEFINITION_MANAGE_GUILD,
)
from squid.core.permissions.domain.models import (
    ALL_AUDIT,
    ALL_GUILDS,
    AccountGrantSubject,
    AuditAction,
    AuditFilters,
    AuditSubjectKind,
    ExternalRoleGrantSubject,
    GrantSubject,
    GuildListFilters,
    PatternMode,
    PermissionSubjectFilters,
    RolePermissionSubject,
)
from squid.core.permissions.models import (
    PermissionAuditEntry,
    PermissionGrant,
    PermissionRole,
    PermissionRoleAssignment,
)
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.validation import (
    FieldErrorCode,
    SimpleIssue,
)

MAX_ROLE_RANK = 999
"""Below `owner`, so no created role can ever be unmanageable by the owner."""


class PermissionAuthorityError(AuthorizationError):
    """The actor does not hold everything they are trying to give away."""

    default_title = tr(t"permissions-outside-authority = Outside your authority")


class PermissionRankError(AuthorizationError):
    """The target role is at or above the actor's own highest role."""

    default_title = tr(t"permissions-role-not-yours = Role is not yours to manage")


class ProtectedRoleError(AuthorizationError):
    """A built-in role cannot be restructured by anyone but the owner."""

    default_title = tr(t"permissions-built-role = Built-in role")


@dataclass(frozen=True, slots=True)
class RoleAccess:
    """A role with what it allows after composition, and what the caller may do with it."""

    role: PermissionRole
    includes: tuple[str, ...]
    """Included patterns, those a built-in role gets from code first."""
    excludes: tuple[str, ...]
    permissions: tuple[str, ...]
    can_manage: bool
    can_assign: bool


class GuildMembers(Protocol):
    """Discord membership, needed to explain an account's permissions inside one guild."""

    async def actor(self, account_id: int, guild_id: int) -> UserActor | None:
        """Return the account with its member roles, or None when it is not a member.

        Raises ServiceUnavailableError when Discord cannot answer.
        """
        ...


class PermissionAdministrationService:
    """Validate administrative changes and commit them with their audit entries.

    Keep delegation checks here so callers do not need to reproduce them in each
    interface that grants permissions or manages roles.
    """

    def __init__(
        self,
        permissions: PermissionService,
        *,
        uow_factory: UnitOfWorkFactory[PermissionAdminUnitOfWork],
        catalogue: Catalogue = CATALOGUE,
        transaction: PermissionAdminUnitOfWork | None = None,
        members: GuildMembers | None = None,
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._uow_factory = uow_factory
        self._permissions = permissions
        self._catalogue = catalogue
        self._transaction = transaction
        self._members = members

    def in_transaction(self, uow: PermissionAdminUnitOfWork) -> PermissionAdministrationService:
        """Reuse policy inside a caller-owned transaction without committing it."""
        return PermissionAdministrationService(
            self._permissions,
            uow_factory=self._uow_factory,
            catalogue=self._catalogue,
            transaction=uow,
            members=self._members,
            actor=self._actor,
        )

    @asynccontextmanager
    async def _read(self) -> AsyncGenerator[PermissionAdminUnitOfWork]:
        if self._transaction is not None:
            yield self._transaction
        else:
            async with self._uow_factory() as uow:
                yield uow

    @asynccontextmanager
    async def _write(self) -> AsyncGenerator[PermissionAdminUnitOfWork]:
        if self._transaction is not None:
            yield self._transaction
            return
        async with self._uow_factory() as uow:
            # Checks such as the last global granter and role cycles read the whole graph.
            await uow.permission_admin.lock_graph()
            yield uow
            await uow.commit()

    async def revision(self) -> int:
        async with self._read() as uow:
            return await uow.permissions.epoch()

    async def resolve_actor(self) -> UserActor:
        """Resolve the caller's capabilities and highest role rank in one transaction."""
        async with self._read() as uow:
            return await self._resolve_actor(uow, self._actor)

    async def _resolve_actor(self, uow: PermissionAdminUnitOfWork, subject: Actor) -> UserActor:
        subject = subject.require_user()
        unrestricted_owner = subject.is_bot_owner and subject.credential_scopes is None
        held = (
            frozenset()
            if unrestricted_owner
            else (await self._permissions.check(subject, *self._catalogue, uow=uow)).allowed_nodes
        )
        return replace(
            subject,
            capabilities=held,
            is_bot_owner=unrestricted_owner,
            highest_permission_rank=await self._highest_rank(uow, subject),
        )

    async def _highest_rank(self, uow: PermissionAdminUnitOfWork, subject: UserActor) -> int:
        if subject.is_bot_owner:
            return MAX_ROLE_RANK + 1
        roles = {role.id: role for role in await uow.permission_admin.list_roles()}
        assignments = await uow.permission_admin.list_assignments(
            filters=PermissionSubjectFilters.for_subject(account_id=subject.account_id, guild_id=subject.guild_id),
        )
        # The same two tests the resolver applies to a rule: an assignment that
        # confers nothing any more must not confer rank either. The store's
        # guild filter admits every account assignment whatever its scope, so
        # the scope test happens here rather than in SQL.
        now = Instant.now()
        held_ranks = [
            roles[assignment.role_id].rank
            for assignment in assignments
            if assignment.role_id in roles
            and _is_live(assignment.expires_at, now)
            and assignment.scope_guild_id in (None, subject.guild_id)
        ]
        # Discord's Manage Server implies the guild-admin built-in, so its rank
        # counts too; otherwise a server administrator could not manage any role
        # they had not also been explicitly assigned.
        if subject.discord_guild_admin:
            bridge = next((role for role in roles.values() if role.builtin_key == BuiltinRoleKeys.GUILD_ADMIN), None)
            if bridge is not None:
                held_ranks.append(bridge.rank)
        return max(held_ranks, default=0)

    # ---- Authorization checks ------------------------------------------

    def _require_authority(self, actor: UserActor, patterns: Iterable[str]) -> None:
        """Reject patterns selecting any current node the actor does not hold."""
        if actor.is_bot_owner:
            return
        for pattern in patterns:
            reached = self._reached(pattern)
            if missing := sorted(reached - actor.capabilities):
                msg = f"{missing[0]} is outside your authority; you cannot grant what you do not hold."
                raise PermissionAuthorityError(msg, public_context={"node": missing[0], "pattern": pattern})

    def _require_rank(self, actor: UserActor, role: PermissionRole) -> None:
        """Refuse managing a role at or above the actor's own highest rank."""
        if actor.is_bot_owner:
            return
        if role.rank >= actor.require_permission_rank():
            msg = (
                f"{role.slug} (rank {role.rank}) is at or above your highest role "
                f"(rank {actor.require_permission_rank()}); you cannot manage it."
            )
            raise PermissionRankError(msg, public_context={"role": role.slug, "rank": role.rank})

    def _require_unprotected(self, actor: UserActor, role: PermissionRole) -> None:
        """Reserve structural edits to protected roles for the bot owner.

        Holding a role's capabilities and outranking it does not authorize changing
        that shared built-in definition.
        """
        if role.protected and not actor.is_bot_owner:
            msg = f"{role.slug} is a built-in role; only the bot owner can restructure it."
            raise ProtectedRoleError(msg, public_context={"role": role.slug})

    def _require_scope(self, actor: UserActor, pattern: str, scope_guild_id: int | None) -> None:
        """Limit guild delegates to guild-scoped nodes in the current server.

        Global granters and the owner bypass this delegation restriction. The resolver
        also prevents guild-scoped grants from satisfying global nodes.
        """
        if actor.is_bot_owner or PERM_GRANT_GLOBAL.name in actor.capabilities:
            return
        if PERM_GRANT_GUILD.name not in actor.capabilities:
            msg = "You cannot grant permissions."
            raise PermissionAuthorityError(msg)
        if scope_guild_id is None or scope_guild_id != actor.guild_id:
            msg = "You may only grant permissions scoped to this server."
            raise PermissionAuthorityError(msg, public_context={"scope_guild_id": scope_guild_id})
        if not self._is_delegable_by_guild_admin(pattern):
            msg = f"{pattern} reaches permissions that are not this server's to grant."
            raise PermissionAuthorityError(msg, public_context={"pattern": pattern})

    def _require_assignment_scope(self, actor: UserActor, leaves: Iterable[str], scope_guild_id: int | None) -> None:
        """Apply the delegation rule to a role's leaves as well as to raw patterns.

        An assignment carries its own scope into resolution and the role's own
        `guild_id` is not consulted there, so a guild delegate assigning a guild
        role at global scope would otherwise hold its nodes in every guild.
        """
        for pattern in leaves:
            self._require_scope(actor, pattern, scope_guild_id)

    def _require_role_management(self, actor: UserActor, role: PermissionRole) -> None:
        node = ROLE_DEFINITION_MANAGE if role.guild_id is None else ROLE_DEFINITION_MANAGE_GUILD
        if not actor.is_bot_owner and node.name not in actor.capabilities:
            msg = f"You need {node.name} to manage this role."
            raise PermissionAuthorityError(msg, public_context={"node": node.name})
        self._require_unprotected(actor, role)
        self._require_rank(actor, role)

    def _reached(self, pattern: str) -> frozenset[str]:
        # A malformed pattern raises InvalidPatternError from the catalogue; a
        # well-formed one matching nothing is refused here, because "every leaf
        # it reaches is allowed" is vacuously true of a typo.
        reached = frozenset(node.name for node in self._catalogue.expand(pattern))
        if not reached:
            msg = f"{pattern} matches no permission node."
            raise ValidationError(msg, public_context={"pattern": pattern})
        return reached

    def check_grant(
        self,
        actor: UserActor,
        *,
        pattern: str,
        effect: Effect,
        scope_guild_id: int | None,
        reason: str | None,
    ) -> None:
        Pattern.parse(pattern)
        self._reached(pattern)
        if effect is Effect.FORBID:
            # Absolute and short-circuiting, so it is owner-only and must say why.
            if not actor.is_bot_owner:
                msg = "Only the bot owner can forbid a permission."
                raise PermissionAuthorityError(msg)
            if not reason:
                msg = "A forbid rule requires a reason."
                raise ValidationError(msg, issues=(SimpleIssue(field="reason", code=FieldErrorCode.INVALID_VALUE),))
        self._require_scope(actor, pattern, scope_guild_id)
        self._require_authority(actor, (pattern,))

    async def check_revoke(
        self,
        uow: PermissionAdminUnitOfWork,
        actor: UserActor,
        *,
        pattern: str,
        account_id: int | None,
        scope_guild_id: int | None,
    ) -> None:
        self._require_scope(actor, pattern, scope_guild_id)
        self._require_authority(actor, (pattern,))
        if account_id is not None and PERM_GRANT_GLOBAL.name in self._reached(pattern):
            await self._refuse_last_global_granter(uow, account_id, pattern, scope_guild_id)

    def check_rank(self, actor: UserActor, role: PermissionRole, rank: int) -> None:
        if not 0 <= rank <= MAX_ROLE_RANK:
            msg = f"Role rank must be between 0 and {MAX_ROLE_RANK}."
            raise ValidationError(msg, issues=(SimpleIssue(field="rank", code=FieldErrorCode.INVALID_VALUE),))
        self._require_role_management(actor, role)
        if not actor.is_bot_owner and rank >= actor.require_permission_rank():
            msg = f"You cannot set a rank at or above your own highest ({actor.require_permission_rank()})."
            raise PermissionRankError(msg, public_context={"rank": rank})

    def check_pattern(self, actor: UserActor, role: PermissionRole, pattern: str, mode: int) -> None:
        Pattern.parse(pattern)
        self._reached(pattern)
        self._require_role_management(actor, role)
        if mode == PatternMode.INCLUDE:
            self._require_authority(actor, (pattern,))
            if role.guild_id is not None and not self._is_delegable_by_guild_admin(pattern):
                msg = f"{pattern} reaches permissions outside this server's scope."
                raise PermissionAuthorityError(msg, public_context={"pattern": pattern})

    async def check_include(
        self, uow: PermissionAdminUnitOfWork, actor: UserActor, role: PermissionRole, included: PermissionRole
    ) -> None:
        self._require_role_management(actor, role)
        if role.id == included.id:
            msg = "A role cannot include itself."
            raise ValidationError(msg)
        # A guild role inside a global role would let one guild's admins change what the
        # global role grants in every guild.
        if included.guild_id is not None and included.guild_id != role.guild_id:
            msg = f"{role.slug} can only include global roles or roles from its own guild."
            raise ValidationError(msg, public_context={"role": role.slug, "included": included.slug})
        roles = await uow.permission_admin.list_roles()
        if self._would_cycle(role.id, included.id, roles):
            msg = f"Including {included.slug} in {role.slug} would create a cycle."
            raise ConflictError(msg, public_context={"role": role.slug, "included": included.slug})
        specs = PermissionRuleSnapshot.role_specs(roles)
        parent_key = str(role.id)
        specs[parent_key] = replace(
            specs[parent_key], includes_roles=(*specs[parent_key].includes_roles, str(included.id))
        )
        try:
            RoleGraph(specs, catalogue=self._catalogue)
        except RoleGraphError as error:
            raise ValidationError(str(error)) from error
        # Including a role gives it to every holder, so it takes the same rank and
        # capabilities as assigning it.
        self._require_rank(actor, included)
        self._require_authority(actor, self.resolved_leaves(included, roles))

    async def check_assignment(
        self,
        uow: PermissionAdminUnitOfWork,
        actor: UserActor,
        role: PermissionRole,
        *,
        scope_guild_id: int | None,
    ) -> None:
        leaves = self.resolved_leaves(role, await uow.permission_admin.list_roles())
        self._require_assignable(actor, role, leaves, scope_guild_id)

    def _require_assignable(
        self, actor: UserActor, role: PermissionRole, leaves: Sequence[str], scope_guild_id: int | None
    ) -> None:
        self._require_rank(actor, role)
        self._require_assignment_scope(actor, leaves, scope_guild_id)
        self._require_authority(actor, leaves)

    async def check_unassignment(
        self, uow: PermissionAdminUnitOfWork, actor: UserActor, role: PermissionRole, scope_guild_id: int | None
    ) -> None:
        self._require_rank(actor, role)
        if role.builtin_key == BuiltinRoleKeys.OWNER:
            msg = "The owner role cannot be unassigned."
            raise ConflictError(msg, public_context={"role": role.slug})
        roles = await uow.permission_admin.list_roles()
        self._require_assignment_scope(actor, self.resolved_leaves(role, roles), scope_guild_id)

    # ---- Direct grants -------------------------------------------------

    async def grant(
        self,
        *,
        subject: GrantSubject,
        pattern: str,
        effect: Effect = Effect.ALLOW,
        scope_guild_id: int | None = None,
        expires_at: Instant | None = None,
        reason: str | None = None,
    ) -> None:
        """Write one allow, deny or forbid rule."""
        account_id = subject.account_id
        discord_role_id = subject.discord_role_id
        guild_id = subject.guild_id
        async with self._write() as uow:
            actor = await self._resolve_actor(uow, self._actor)
            self.check_grant(actor, pattern=pattern, effect=effect, scope_guild_id=scope_guild_id, reason=reason)
            await uow.permission_admin.upsert_grant(
                pattern=pattern,
                effect=int(effect),
                subject_account_id=account_id,
                subject_role_id=discord_role_id,
                subject_guild_id=guild_id if discord_role_id is not None else None,
                scope_guild_id=scope_guild_id,
                expires_at=expires_at,
                granted_by_account_id=actor.account_id,
                reason=reason,
                audit=AuditEntry(
                    action=AuditAction.GRANT,
                    actor_account_id=actor.account_id,
                    subject_kind=AuditSubjectKind.ACCOUNT if account_id is not None else AuditSubjectKind.DISCORD_ROLE,
                    subject_id=account_id if account_id is not None else discord_role_id,
                    subject_guild_id=guild_id,
                    pattern=pattern,
                    scope_guild_id=scope_guild_id,
                    effect=int(effect),
                    expires_at=expires_at,
                    reason=reason,
                ),
            )

    async def revoke(self, *, subject: GrantSubject, pattern: str, scope_guild_id: int | None = None) -> bool:
        """Remove a stored rule, returning whether it existed.

        Remaining rules determine the result; the catalogue default applies only if
        none match.
        """
        account_id = subject.account_id
        discord_role_id = subject.discord_role_id
        async with self._write() as uow:
            actor = await self._resolve_actor(uow, self._actor)
            await self.check_revoke(uow, actor, pattern=pattern, account_id=account_id, scope_guild_id=scope_guild_id)
            return await uow.permission_admin.delete_grant(
                pattern=pattern,
                subject_account_id=account_id,
                subject_role_id=discord_role_id,
                scope_guild_id=scope_guild_id,
                audit=AuditEntry(
                    action=AuditAction.REVOKE,
                    actor_account_id=actor.account_id,
                    subject_kind=AuditSubjectKind.ACCOUNT if account_id is not None else AuditSubjectKind.DISCORD_ROLE,
                    subject_id=account_id if account_id is not None else discord_role_id,
                    subject_guild_id=subject.guild_id,
                    pattern=pattern,
                    scope_guild_id=scope_guild_id,
                ),
            )

    async def _refuse_last_global_granter(
        self, uow: PermissionAdminUnitOfWork, account_id: int, pattern: str, scope_guild_id: int | None
    ) -> None:
        """Reject revoking the last live direct allow for global grants.

        This recovery safeguard looks at matching direct grants, not resolved authority:
        role assignments, scope, and competing deny or forbid rules are not evaluated.
        """
        now = Instant.now()
        granting = [
            rule
            for rule in await uow.permission_admin.list_rules()
            if rule.effect == int(Effect.ALLOW)
            and rule.subject_account_id is not None
            and _is_live(rule.expires_at, now)
            and PERM_GRANT_GLOBAL in self._catalogue.expand(rule.pattern)
        ]
        remaining = [
            rule
            for rule in granting
            if (rule.subject_account_id, rule.pattern, rule.scope_guild_id) != (account_id, pattern, scope_guild_id)
        ]
        if granting and not remaining:
            msg = "That would remove the last holder of perm.grant.global."
            raise ConflictError(msg, public_context={"pattern": pattern, "account_id": account_id})

    async def rules_for(self, *, filters: PermissionSubjectFilters) -> tuple[PermissionGrant, ...]:
        """List stored direct grants matching the supplied subject and guild filters."""
        async with self._read() as uow:
            return await uow.permission_admin.list_rules(
                filters=filters,
            )

    async def assignments_for(self, *, filters: PermissionSubjectFilters) -> tuple[PermissionRoleAssignment, ...]:
        """List permission-role assignments matching the supplied subject and guild filters."""
        async with self._read() as uow:
            return await uow.permission_admin.list_assignments(
                filters=filters,
            )

    async def audit(self, *, guild_id: int | None = None, limit: int = 20) -> tuple[PermissionAuditEntry, ...]:
        """The most recent permission mutations."""
        async with self._read() as uow:
            return (
                await uow.permission_admin.list_audit(
                    filters=AuditFilters(() if guild_id is None else (guild_id,)), page_size=limit
                )
            ).items

    async def audit_page(
        self, *, filters: AuditFilters = ALL_AUDIT, selector: PageSelector = FIRST_PAGE, page_size: int = 20
    ) -> Page[PermissionAuditEntry]:
        """Page permission mutations newest first."""
        async with self._read() as uow:
            return await uow.permission_admin.list_audit(filters=filters, selector=selector, page_size=page_size)

    async def stored_grant(self, grant_id: int) -> PermissionGrant:
        async with self._read() as uow:
            found = next((rule for rule in await uow.permission_admin.list_rules() if rule.id == grant_id), None)
        if found is None:
            msg = f"No permission grant {grant_id}."
            raise NotFoundError(msg, resource="permission_grant")
        return found

    async def revoke_stored(self, grant_id: int) -> None:
        """Revoke one stored grant by ID, with the same checks as `revoke`."""
        grant = await self.stored_grant(grant_id)
        await self.revoke(subject=subject_of(grant), pattern=grant.pattern, scope_guild_id=grant.scope_guild_id)

    async def stored_assignment(self, assignment_id: int) -> PermissionRoleAssignment:
        async with self._read() as uow:
            assignments = await uow.permission_admin.list_assignments()
        found = next((assignment for assignment in assignments if assignment.id == assignment_id), None)
        if found is None:
            msg = f"No role assignment {assignment_id}."
            raise NotFoundError(msg, resource="permission_assignment")
        return found

    async def unassign_stored(self, assignment_id: int) -> None:
        """Remove one stored assignment by ID, with the same checks as `unassign`."""
        assignment = await self.stored_assignment(assignment_id)
        role = await self.role_by_id(assignment.role_id)
        await self.unassign(role, subject=subject_of(assignment), scope_guild_id=assignment.scope_guild_id)

    async def explain(
        self, subject: GrantSubject, *, guild_id: int | None = None, nodes: Sequence[str] = ()
    ) -> tuple[Decision, ...]:
        """Resolve `nodes`, or every node the caller may inspect, for one subject.

        Without `guild_id`, an account is resolved as it is everywhere: only global
        rules apply. With it, the account's member roles in that guild count too, so
        Discord must answer. A Discord role is always resolved in its own guild.
        Callers who cannot grant globally or manage global roles see only guild-scoped
        nodes, as `/access` shows them.
        """
        await self._permissions.require(self._actor, PERM_SUBJECT_INSPECT)
        if unknown := [name for name in nodes if name not in self._catalogue]:
            msg = f"Unknown permission node {unknown[0]!r}."
            raise ValidationError(
                msg,
                issues=(SimpleIssue(field="/query/node", code=FieldErrorCode.UNKNOWN_OPTION),),
            )
        caller = await self._permissions.check(self._actor, PERM_GRANT_GLOBAL, ROLE_DEFINITION_MANAGE, mode="any")
        visible = [
            node.name
            for node in self._catalogue.values()
            if (not nodes or node.name in nodes) and (caller.allowed or node.scope is NodeScope.GUILD)
        ]
        target: UserActor | RolePermissionSubject
        if isinstance(subject, ExternalRoleGrantSubject):
            target = RolePermissionSubject(
                guild_id=subject.guild_id, discord_role_ids=frozenset({subject.discord_role_id})
            )
        elif guild_id is None:
            target = UserActor(account_id=subject.account_id)
        elif self._members is None:
            msg = "Discord membership is unavailable in this process."
            raise ServiceUnavailableError(msg, resource="discord")
        else:
            member = await self._members.actor(subject.account_id, guild_id)
            target = member or UserActor(account_id=subject.account_id, guild_id=guild_id)
        return (await self._permissions.check(target, *visible)).decisions

    async def holders(self, node: str) -> tuple[tuple[SubjectContext, Decision], ...]:
        """Say who a stored rule or role allows or denies one permission, and where.

        Accounts are checked outside any guild and in each guild one of their rules is limited
        to. Members who hold it only through a Discord role are not listed; the role is.
        """
        await self._permissions.require(self._actor, PERM_SUBJECT_INSPECT)
        if node not in self._catalogue:
            msg = f"Unknown permission node {node!r}."
            raise NotFoundError(msg, resource="permission_node")
        async with self._read() as uow:
            held: list[tuple[SubjectContext, Decision]] = []
            for context in await self._stored_contexts(uow):
                (decision,) = (await self._permissions.check(_actor_in(context), node, uow=uow)).decisions
                if decision.decisive_rule is not None:
                    held.append((context, decision))
            return tuple(held)

    # ---- Grouped changes -----------------------------------------------

    async def apply(self, changes: Sequence[PermissionChange], *, revision: int) -> None:
        """Save every change or none.

        Raises ConflictError if permissions changed since `revision` was previewed.
        """
        async with self._write() as uow:
            if await uow.permissions.epoch() != revision:
                msg = tr(t"permissions-changed-since-preview = Permissions changed meanwhile. Review the change again.")
                raise ConflictError(msg)
            await self._apply(uow, changes)

    async def preview(self, changes: Sequence[PermissionChange], *, guild_id: int | None = None) -> ChangePreview:
        """Work out what `changes` would do, with every check `apply` makes, and save nothing.

        An account is checked outside any guild and in each guild one of its rules is limited to.
        With `guild_id`, a change to one account is also checked with its roles in that guild.
        """
        await self._permissions.require(self._actor, PERM_SUBJECT_INSPECT)
        async with self._uow_factory() as uow:
            revision = await uow.permission_admin.lock_graph()
            subjects = await self._changed_subjects(uow, changes)
            contexts = {
                *await self._stored_contexts(uow, subjects),
                *(
                    SubjectContext(change.subject, change.scope_guild_id)
                    for change in changes
                    if isinstance(change.subject, AccountGrantSubject)
                ),
            }
            actors = {context: _actor_in(context) for context in contexts}
            memberships_known = True
            if guild_id is not None and self._members is not None and len(subjects) == 1:
                (subject,) = subjects
                if isinstance(subject, AccountGrantSubject):
                    try:
                        member = await self._members.actor(subject.account_id, guild_id)
                    except ServiceUnavailableError:
                        memberships_known = False
                    else:
                        if member is not None:
                            actors[SubjectContext(subject, guild_id)] = member

            async def decide() -> dict[SubjectContext, tuple[Decision, ...]]:
                return {
                    context: (await self._permissions.check(actor, *self._catalogue, uow=uow)).decisions
                    for context, actor in actors.items()
                }

            before = await decide()
            await self._apply(uow, changes)
            after = await decide()
            # Leaving without a commit rolls every change back.
        return ChangePreview(
            revision,
            tuple(
                effect
                for context in actors
                if not (effect := AccessEffect.between(context, before[context], after[context])).is_empty
            ),
            subjects,
            memberships_known,
        )

    async def _apply(self, uow: PermissionAdminUnitOfWork, changes: Sequence[PermissionChange]) -> None:
        inner = self.in_transaction(uow)
        for change in changes:
            await change.apply(inner)

    async def _changed_subjects(
        self, uow: PermissionAdminUnitOfWork, changes: Sequence[PermissionChange]
    ) -> frozenset[GrantSubject]:
        named = {change.subject for change in changes if change.subject is not None}
        edited = [change.role_id for change in changes if change.subject is None and change.role_id is not None]
        if edited:
            reaching = roles_reaching(edited, await uow.permission_admin.list_roles())
            named.update(
                subject_of(row) for row in await uow.permission_admin.list_assignments() if row.role_id in reaching
            )
        return frozenset(named)

    async def _stored_contexts(
        self, uow: PermissionAdminUnitOfWork, subjects: frozenset[GrantSubject] | None = None
    ) -> tuple[SubjectContext, ...]:
        """Return where to check each subject, or every subject with a stored rule or role."""
        scopes: defaultdict[GrantSubject, set[int | None]] = defaultdict(set)
        for row in (*await uow.permission_admin.list_rules(), *await uow.permission_admin.list_assignments()):
            scopes[subject_of(row)].add(row.scope_guild_id)
        contexts: list[SubjectContext] = []
        for subject in scopes if subjects is None else subjects:
            if isinstance(subject, ExternalRoleGrantSubject):
                contexts.append(SubjectContext(subject, subject.guild_id))
            else:
                contexts.extend(SubjectContext(subject, guild) for guild in {None, *scopes[subject]})
        return tuple(contexts)

    # ---- Permission roles ----------------------------------------------

    async def role_access(self, *, filters: GuildListFilters = ALL_GUILDS) -> tuple[RoleAccess, ...]:
        """Describe each role visible from the selected guilds, highest rank first."""
        async with self._read() as uow:
            actor = await self._resolve_actor(uow, self._actor)
            roles = await uow.permission_admin.list_roles()
        specs = PermissionRuleSnapshot.role_specs(roles)
        found: list[RoleAccess] = []
        for role in sorted(roles, key=lambda role: (-role.rank, role.slug)):
            if filters.guild_ids and role.guild_id is not None and role.guild_id not in filters.guild_ids:
                continue
            permissions = self.resolved_leaves(role, roles)
            spec = specs[str(role.id)]
            found.append(
                RoleAccess(
                    role,
                    tuple(str(pattern) for pattern in spec.includes),
                    tuple(str(pattern) for pattern in spec.excludes),
                    permissions,
                    can_manage=_permitted(partial(self._require_role_management, actor, role)),
                    can_assign=_permitted(partial(self._require_assignable, actor, role, permissions, None)),
                )
            )
        return tuple(found)

    async def roles(self, *, filters: GuildListFilters = ALL_GUILDS) -> tuple[PermissionRole, ...]:
        """Every role visible from one guild, highest rank first."""
        async with self._read() as uow:
            roles = await uow.permission_admin.list_roles(filters=filters)
            return tuple(sorted(roles, key=lambda role: (-role.rank, role.slug)))

    async def role(self, slug: str, *, guild_id: int | None = None) -> PermissionRole:
        async with self._read() as uow:
            found = await uow.permission_admin.get_role(slug, guild_id=guild_id)
            if found is None:
                msg = f"No permission role named {slug!r}."
                raise NotFoundError(msg, public_context={"role": slug})
            return found

    def resolved_leaves(self, role: PermissionRole, roles: Sequence[PermissionRole]) -> tuple[str, ...]:
        """The node names a role actually confers, composition and subtraction applied."""
        specs = PermissionRuleSnapshot.role_specs(roles)
        catalogue = self._permissions.catalogue
        expansion = expand_role(str(role.id), specs, catalogue=catalogue)
        leaves: set[str] = set()
        for pattern in expansion.includes:
            leaves.update(node.name for node in catalogue.expand(pattern))
        return tuple(sorted(leaves - expansion.excluded))

    def _is_delegable_by_guild_admin(self, pattern: str) -> bool:
        """Return whether a valid pattern selects only guild-scoped catalogue nodes.

        Malformed patterns and patterns matching no current node return False.
        """
        try:
            scopes = self._permissions.catalogue.scopes_reached(pattern)
        except InvalidPatternError:
            return False
        return bool(scopes) and scopes <= {NodeScope.GUILD}

    async def role_by_id(self, role_id: int) -> PermissionRole:
        async with self._read() as uow:
            found = next((role for role in await uow.permission_admin.list_roles() if role.id == role_id), None)
        if found is None:
            msg = f"No permission role {role_id}."
            raise NotFoundError(msg, resource="permission_role")
        return found

    async def reserve_role_identity(self) -> int:
        async with self._read() as uow:
            return await uow.permission_admin.reserve_role_identity()

    def check_role_creation(self, actor: UserActor, *, rank: int, guild_id: int | None) -> None:
        if not 0 <= rank <= MAX_ROLE_RANK:
            msg = f"Role rank must be between 0 and {MAX_ROLE_RANK}."
            raise ValidationError(msg, issues=(SimpleIssue(field="rank", code=FieldErrorCode.INVALID_VALUE),))
        node = ROLE_DEFINITION_MANAGE if guild_id is None else ROLE_DEFINITION_MANAGE_GUILD
        if not actor.is_bot_owner and node.name not in actor.capabilities:
            msg = f"You need {node.name} to create this role."
            raise PermissionAuthorityError(msg, public_context={"node": node.name})
        if not actor.is_bot_owner and rank >= actor.require_permission_rank():
            msg = f"You cannot create a role at rank {rank}; your own highest is {actor.require_permission_rank()}."
            raise PermissionRankError(msg, public_context={"rank": rank})

    async def create_role(
        self, *, slug: str, name: str, description: str | None = None, guild_id: int | None = None, rank: int = 0
    ) -> PermissionRole:
        """Create an empty role. Patterns are added separately, each gated."""
        async with self._write() as uow:
            actor = await self._resolve_actor(uow, self._actor)
            self.check_role_creation(actor, rank=rank, guild_id=guild_id)
            if await uow.permission_admin.get_role(slug, guild_id=guild_id) is not None:
                msg = f"A role named {slug!r} already exists here."
                raise ConflictError(msg, public_context={"role": slug})
            return await uow.permission_admin.create_role(
                slug=slug,
                name=name,
                description=description,
                guild_id=guild_id,
                rank=rank,
                created_by_account_id=actor.account_id,
                audit=AuditEntry(
                    action=AuditAction.ROLE_CREATE,
                    actor_account_id=actor.account_id,
                    subject_guild_id=guild_id,
                    reason=description,
                    details={"slug": slug, "rank": rank},
                ),
            )

    async def delete_role(self, role: PermissionRole) -> bool:
        async with self._write() as uow:
            actor = await self._resolve_actor(uow, self._actor)
            self._require_role_management(actor, role)
            return await uow.permission_admin.delete_role(
                role.id,
                audit=AuditEntry(
                    action=AuditAction.ROLE_DELETE,
                    actor_account_id=actor.account_id,
                    role_id=role.id,
                    subject_guild_id=role.guild_id,
                    details={"slug": role.slug},
                ),
            )

    async def set_rank(self, role: PermissionRole, rank: int) -> None:
        async with self._write() as uow:
            actor = await self._resolve_actor(uow, self._actor)
            self.check_rank(actor, role, rank)
            await uow.permission_admin.set_role_rank(
                role.id,
                rank,
                audit=AuditEntry(
                    action=AuditAction.ROLE_RANK,
                    actor_account_id=actor.account_id,
                    role_id=role.id,
                    subject_guild_id=role.guild_id,
                    details={"slug": role.slug, "rank": rank},
                ),
            )

    async def add_pattern(self, role: PermissionRole, pattern: str, *, mode: int = PatternMode.INCLUDE) -> None:
        """Include or exclude a pattern from a role.

        Includes require the actor to hold every selected node. Exclusions only narrow
        the role, so they require management authority but not the excluded permissions.
        """
        async with self._write() as uow:
            actor = await self._resolve_actor(uow, self._actor)
            self.check_pattern(actor, role, pattern, mode)
            await uow.permission_admin.set_role_pattern(
                role.id,
                pattern,
                mode,
                added_by_account_id=actor.account_id,
                audit=AuditEntry(
                    action=AuditAction.ROLE_INCLUDE if mode == PatternMode.INCLUDE else AuditAction.ROLE_EXCLUDE,
                    actor_account_id=actor.account_id,
                    role_id=role.id,
                    subject_guild_id=role.guild_id,
                    pattern=pattern,
                    details={"slug": role.slug},
                ),
            )

    async def remove_pattern(self, role: PermissionRole, pattern: str) -> bool:
        async with self._write() as uow:
            actor = await self._resolve_actor(uow, self._actor)
            self._require_role_management(actor, role)
            return await uow.permission_admin.remove_role_pattern(
                role.id,
                pattern,
                audit=AuditEntry(
                    action=AuditAction.ROLE_PATTERN_REMOVE,
                    actor_account_id=actor.account_id,
                    role_id=role.id,
                    subject_guild_id=role.guild_id,
                    pattern=pattern,
                    details={"slug": role.slug},
                ),
            )

    async def add_include(self, role: PermissionRole, included: PermissionRole) -> None:
        """Compose one role into another.

        Refuse cycles, and refuse a guild role unless `role` belongs to the same guild.
        """
        async with self._write() as uow:
            actor = await self._resolve_actor(uow, self._actor)
            await self.check_include(uow, actor, role, included)
            await uow.permission_admin.add_role_include(
                role.id,
                included.id,
                added_by_account_id=actor.account_id,
                audit=AuditEntry(
                    action=AuditAction.ROLE_COMPOSE,
                    actor_account_id=actor.account_id,
                    role_id=role.id,
                    subject_guild_id=role.guild_id,
                    details={"slug": role.slug, "included": included.slug},
                ),
            )

    @staticmethod
    def _would_cycle(role_id: int, included_id: int, roles: Sequence[PermissionRole]) -> bool:
        edges = {role.id: role.includes_roles for role in roles}
        seen: set[int] = set()
        frontier = [included_id]
        while frontier:
            current = frontier.pop()
            if current == role_id:
                return True
            if current in seen:
                continue
            seen.add(current)
            frontier.extend(edges.get(current, ()))
        return False

    async def remove_include(self, role: PermissionRole, included: PermissionRole) -> bool:
        async with self._write() as uow:
            actor = await self._resolve_actor(uow, self._actor)
            self._require_role_management(actor, role)
            return await uow.permission_admin.remove_role_include(
                role.id,
                included.id,
                audit=AuditEntry(
                    action=AuditAction.ROLE_DECOMPOSE,
                    actor_account_id=actor.account_id,
                    role_id=role.id,
                    subject_guild_id=role.guild_id,
                    details={"slug": role.slug, "included": included.slug},
                ),
            )

    async def assign(
        self,
        role: PermissionRole,
        *,
        subject: GrantSubject,
        scope_guild_id: int | None = None,
        expires_at: Instant | None = None,
        reason: str | None = None,
    ) -> None:
        """Give a role to an account or to everyone holding a Discord role."""
        account_id = subject.account_id
        discord_role_id = subject.discord_role_id
        guild_id = subject.guild_id
        async with self._write() as uow:
            actor = await self._resolve_actor(uow, self._actor)
            await self.check_assignment(uow, actor, role, scope_guild_id=scope_guild_id)
            await uow.permission_admin.assign_role(
                role.id,
                subject_account_id=account_id,
                subject_role_id=discord_role_id,
                subject_guild_id=guild_id if discord_role_id is not None else None,
                scope_guild_id=scope_guild_id,
                expires_at=expires_at,
                granted_by_account_id=actor.account_id,
                reason=reason,
                audit=AuditEntry(
                    action=AuditAction.ROLE_ASSIGN,
                    actor_account_id=actor.account_id,
                    subject_kind=AuditSubjectKind.ACCOUNT if account_id is not None else AuditSubjectKind.DISCORD_ROLE,
                    subject_id=account_id if account_id is not None else discord_role_id,
                    subject_guild_id=guild_id,
                    role_id=role.id,
                    scope_guild_id=scope_guild_id,
                    expires_at=expires_at,
                    reason=reason,
                    details={"slug": role.slug},
                ),
            )

    async def unassign(self, role: PermissionRole, *, subject: GrantSubject, scope_guild_id: int | None = None) -> bool:
        account_id = subject.account_id
        discord_role_id = subject.discord_role_id
        async with self._write() as uow:
            actor = await self._resolve_actor(uow, self._actor)
            await self.check_unassignment(uow, actor, role, scope_guild_id)
            return await uow.permission_admin.unassign_role(
                role.id,
                subject_account_id=account_id,
                subject_role_id=discord_role_id,
                scope_guild_id=scope_guild_id,
                audit=AuditEntry(
                    action=AuditAction.ROLE_UNASSIGN,
                    actor_account_id=actor.account_id,
                    subject_kind=AuditSubjectKind.ACCOUNT if account_id is not None else AuditSubjectKind.DISCORD_ROLE,
                    subject_id=account_id if account_id is not None else discord_role_id,
                    subject_guild_id=subject.guild_id,
                    role_id=role.id,
                    scope_guild_id=scope_guild_id,
                    details={"slug": role.slug},
                ),
            )


def subject_of(row: PermissionGrant | PermissionRoleAssignment) -> GrantSubject:
    """The account or Discord role a stored grant or assignment belongs to."""
    if row.subject_account_id is not None:
        return AccountGrantSubject(row.subject_account_id)
    assert row.subject_guild_id is not None and row.subject_role_id is not None
    return ExternalRoleGrantSubject(guild_id=row.subject_guild_id, discord_role_id=row.subject_role_id)


def _actor_in(context: SubjectContext) -> PermissionSubject:
    """Return the subject with stored rules only, without looking up an account's Discord roles."""
    subject = context.subject
    if isinstance(subject, ExternalRoleGrantSubject):
        return RolePermissionSubject(guild_id=subject.guild_id, discord_role_ids=frozenset({subject.discord_role_id}))
    return UserActor(account_id=subject.account_id, guild_id=context.guild_id)


def _permitted(require: Callable[[], None]) -> bool:
    try:
        require()
    except AuthorizationError:
        return False
    return True


def _is_live(expires_at: Instant | None, now: Instant) -> bool:
    """Whether a stored row still confers anything, on the resolver's terms."""
    return expires_at is None or expires_at > now


def effect_label(effect: int) -> str:
    """Return the command display label for an effect, or `?` for an unknown value."""
    return {int(Effect.ALLOW): "allow", int(Effect.DENY): "deny", int(Effect.FORBID): "forbid"}.get(effect, "?")
