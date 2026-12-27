"""Application ports for permissions."""

from dataclasses import dataclass
from typing import Protocol

from whenever import Instant

from squid.core.actors import Actor, UserActor
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.domain import PermissionCheck
from squid.core.permissions.domain.models import (
    ALL_AUDIT,
    ALL_GUILDS,
    ALL_SUBJECTS,
    AuditAction,
    AuditFilters,
    AuditSubjectKind,
    GuildListFilters,
    PermissionSubjectFilters,
    RolePermissionSubject,
)
from squid.core.permissions.models import (
    PermissionAuditEntry,
    PermissionGrant,
    PermissionRole,
    PermissionRoleAssignment,
)
from squid.core.unit_of_work import UnitOfWork

type PermissionSubject = UserActor | RolePermissionSubject


@dataclass(frozen=True, slots=True)
class SubjectRecords:
    """Stored inputs from which PermissionService assembles a subject's rules.

    Grants and assignments belong to the subject. Subjects with assignments or the guild-admin
    bridge also receive the role definitions needed to expand composed roles.
    The epoch is the shared permission-change counter read before these records;
    the cache discards their assembled rules once it observes a newer epoch.
    """

    epoch: int
    subject: PermissionSubject
    roles: tuple[PermissionRole, ...] = ()
    grants: tuple[PermissionGrant, ...] = ()
    assignments: tuple[PermissionRoleAssignment, ...] = ()


class PermissionRepository(Protocol):
    """Persistence operations required by :class:`PermissionService`."""

    async def load_for_subject(self, subject: PermissionSubject) -> SubjectRecords:
        """Load and bind rule sources to exactly this identity and context."""
        ...

    async def epoch(self) -> int:
        """The current permission epoch, bumped by any permission write."""
        ...


class ActorPermissionChecker(Protocol):
    """Evaluate permission nodes when an adapter constructs a voting actor."""

    async def check(self, subject: Actor, *nodes: str) -> PermissionCheck: ...


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """Audit details to append in the same transaction as a permission change."""

    action: AuditAction
    actor_account_id: int | None = None
    subject_kind: AuditSubjectKind | None = None
    subject_id: int | None = None
    subject_guild_id: int | None = None
    pattern: str | None = None
    role_id: int | None = None
    scope_guild_id: int | None = None
    effect: int | None = None
    expires_at: Instant | None = None
    reason: str | None = None
    details: dict[str, object] | None = None


class PermissionAdminRepository(Protocol):
    """Permission mutations and administrative queries.

    Each mutation adds its supplied audit entry to the caller's transaction;
    deletions only record an entry when a row was removed.
    """

    async def lock_graph(self) -> int:
        """Hold off other permission changes until this transaction ends; return the current epoch."""
        ...

    async def upsert_grant(
        self,
        *,
        pattern: str,
        effect: int,
        subject_account_id: int | None,
        subject_role_id: int | None,
        subject_guild_id: int | None,
        scope_guild_id: int | None,
        expires_at: Instant | None,
        granted_by_account_id: int | None,
        reason: str | None,
        audit: AuditEntry,
    ) -> PermissionGrant: ...

    async def delete_grant(
        self,
        *,
        pattern: str,
        subject_account_id: int | None,
        subject_role_id: int | None,
        scope_guild_id: int | None,
        audit: AuditEntry,
    ) -> bool: ...

    async def list_rules(
        self,
        *,
        filters: PermissionSubjectFilters = ALL_SUBJECTS,
    ) -> tuple[PermissionGrant, ...]: ...

    async def list_assignments(
        self,
        *,
        filters: PermissionSubjectFilters = ALL_SUBJECTS,
    ) -> tuple[PermissionRoleAssignment, ...]: ...

    async def list_roles(self, *, filters: GuildListFilters = ALL_GUILDS) -> tuple[PermissionRole, ...]: ...

    async def get_role(self, key: str | int, *, guild_id: int | None = None) -> PermissionRole | None: ...

    async def role_slug_available(self, slug: str, guild_id: int | None, role_id: int | None = None) -> bool: ...

    async def get_grant(self, grant_id: int) -> PermissionGrant | None: ...

    async def get_assignment(self, assignment_id: int) -> PermissionRoleAssignment | None: ...

    async def reserve_role_identity(self) -> int: ...

    async def create_role(
        self,
        *,
        slug: str,
        name: str,
        description: str | None,
        guild_id: int | None,
        rank: int,
        created_by_account_id: int | None,
        audit: AuditEntry,
    ) -> PermissionRole: ...

    async def delete_role(self, role_id: int, *, audit: AuditEntry) -> bool: ...

    async def set_role_rank(self, role_id: int, rank: int, *, audit: AuditEntry) -> None: ...

    async def set_role_pattern(
        self,
        role_id: int,
        pattern: str,
        mode: int,
        *,
        added_by_account_id: int | None,
        audit: AuditEntry,
    ) -> None: ...

    async def remove_role_pattern(self, role_id: int, pattern: str, *, audit: AuditEntry) -> bool: ...

    async def add_role_include(
        self,
        role_id: int,
        included_role_id: int,
        *,
        added_by_account_id: int | None,
        audit: AuditEntry,
    ) -> None: ...

    async def remove_role_include(self, role_id: int, included_role_id: int, *, audit: AuditEntry) -> bool: ...

    async def assign_role(
        self,
        role_id: int,
        *,
        subject_account_id: int | None,
        subject_role_id: int | None,
        subject_guild_id: int | None,
        scope_guild_id: int | None,
        expires_at: Instant | None,
        granted_by_account_id: int | None,
        reason: str | None,
        audit: AuditEntry,
    ) -> PermissionRoleAssignment: ...

    async def unassign_role(
        self,
        role_id: int,
        *,
        subject_account_id: int | None,
        subject_role_id: int | None,
        scope_guild_id: int | None,
        audit: AuditEntry,
    ) -> bool: ...

    async def list_audit(
        self, *, filters: AuditFilters = ALL_AUDIT, selector: PageSelector = FIRST_PAGE, page_size: int = 20
    ) -> Page[PermissionAuditEntry]:
        """Entries newest first."""
        ...


class PermissionUnitOfWork(UnitOfWork, Protocol):
    @property
    def permissions(self) -> PermissionRepository: ...


class PermissionAdminUnitOfWork(PermissionUnitOfWork, Protocol):
    @property
    def permission_admin(self) -> PermissionAdminRepository: ...
