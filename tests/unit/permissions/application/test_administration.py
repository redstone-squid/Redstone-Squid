"""Permission administration and delegation checks.

An editor's capabilities limit what they can grant, and their role rank limits which roles
they can manage.
"""

import dataclasses
from functools import partial

import pytest
from whenever import Instant

from squid.core.actors import UserActor
from squid.core.errors import ConflictError
from squid.core.pagination import FIRST_PAGE, Page, PageSelector, offset_page
from squid.core.permissions.application import PermissionService
from squid.core.permissions.application.administration import (
    PermissionAdministrationService,
    PermissionAuthorityError,
    PermissionRankError,
)
from squid.core.permissions.application.ports import AuditEntry, PermissionSubject, SubjectRecords
from squid.core.permissions.domain import BUILTIN_ROLES_BY_KEY, Effect
from squid.core.permissions.domain.models import (
    ALL_AUDIT,
    ALL_GUILDS,
    AccountGrantSubject,
    AuditFilters,
    GuildListFilters,
    PatternMode,
)
from squid.core.permissions.models import (
    PermissionAuditEntry,
    PermissionGrant,
    PermissionRole,
    PermissionRoleAssignment,
)
from tests.support.database import TEST_WORKER
from tests.support.unit_of_work import CommittedState, FakeUnitOfWork

GUILD = 555


class FakeStore:
    """State for administration checks, shared by the read and write ports.

    Actor loads filter account grants and assignments; Discord role subjects are
    not modeled. Some removal methods only record
    the audit call, so their storage behavior needs integration coverage.
    """

    def __init__(self, *, roles: tuple[PermissionRole, ...] = (), rules: tuple[PermissionGrant, ...] = ()) -> None:
        builtin = tuple(
            PermissionRole(
                id=index + 1,
                slug=role.key,
                guild_id=None,
                builtin_key=role.key,
                rank=role.rank,
                protected=True,
            )
            for index, role in enumerate(BUILTIN_ROLES_BY_KEY.values())
        )
        self.roles = {role.id: role for role in (*builtin, *roles)}
        self.rules = list(rules)
        self.assignments: list[PermissionRoleAssignment] = []
        self.audit_entries: list[AuditEntry] = []
        self._next_id = 100

    async def lock_graph(self) -> int:
        return 1

    # read side ---------------------------------------------------------
    async def load_for_subject(self, subject: PermissionSubject) -> SubjectRecords:
        account_id = subject.account_id if isinstance(subject, UserActor) else None
        return SubjectRecords(
            epoch=1,
            roles=tuple(self.roles.values()),
            grants=tuple(
                PermissionGrant(
                    pattern=rule.pattern,
                    effect=rule.effect,
                    subject_account_id=rule.subject_account_id,
                    scope_guild_id=rule.scope_guild_id,
                )
                for rule in self.rules
                if rule.subject_account_id == account_id
            ),
            assignments=tuple(
                PermissionRoleAssignment(
                    role_id=assignment.role_id,
                    subject_account_id=assignment.subject_account_id,
                    scope_guild_id=assignment.scope_guild_id,
                )
                for assignment in self.assignments
                if assignment.subject_account_id == account_id
            ),
            subject=subject,
        )

    async def epoch(self) -> int:
        return 1

    # write side --------------------------------------------------------
    async def upsert_grant(self, *, audit: AuditEntry, **kwargs) -> None:
        self._next_id += 1
        self.rules.append(
            PermissionGrant(
                id=self._next_id,
                pattern=kwargs["pattern"],
                effect=kwargs["effect"],
                subject_account_id=kwargs["subject_account_id"],
                subject_role_id=kwargs["subject_role_id"],
                scope_guild_id=kwargs["scope_guild_id"],
                reason=kwargs["reason"],
            )
        )
        self.audit_entries.append(audit)

    async def delete_grant(self, *, pattern, subject_account_id, subject_role_id, scope_guild_id, audit) -> bool:
        before = len(self.rules)
        self.rules = [
            rule
            for rule in self.rules
            if not (rule.pattern == pattern and rule.subject_account_id == subject_account_id)
        ]
        self.audit_entries.append(audit)
        return len(self.rules) != before

    async def list_rules(self, **_kwargs: object) -> tuple[PermissionGrant, ...]:
        return tuple(self.rules)

    async def list_assignments(self, **_kwargs: object) -> tuple[PermissionRoleAssignment, ...]:
        return tuple(self.assignments)

    async def list_roles(self, *, filters: GuildListFilters = ALL_GUILDS) -> tuple[PermissionRole, ...]:
        return tuple(self.roles.values())

    async def get_role(self, key: str | int, *, guild_id: int | None = None) -> PermissionRole | None:
        if isinstance(key, int):
            return self.roles.get(key)
        matches = {role.guild_id: role for role in self.roles.values() if role.slug == key}
        return matches.get(guild_id) or matches.get(None)

    async def role_slug_available(self, slug: str, guild_id: int | None, role_id: int | None = None) -> bool:
        return all(r.slug != slug or r.guild_id != guild_id or r.id == role_id for r in self.roles.values())

    async def get_grant(self, grant_id: int) -> PermissionGrant | None:
        return next((row for row in self.rules if row.id == grant_id), None)

    async def get_assignment(self, assignment_id: int) -> PermissionRoleAssignment | None:
        return next((row for row in self.assignments if row.id == assignment_id), None)

    async def reserve_role_identity(self) -> int:
        return max(self.roles, default=0) + 1

    async def create_role(
        self, *, slug, name, description, guild_id, rank, created_by_account_id, audit
    ) -> PermissionRole:
        self._next_id += 1
        role = PermissionRole(
            id=self._next_id, slug=slug, guild_id=guild_id, builtin_key=None, rank=rank, protected=False
        )
        self.roles[role.id] = role
        self.audit_entries.append(audit)
        return role

    async def delete_role(self, role_id: int, *, audit: AuditEntry) -> bool:
        self.audit_entries.append(audit)
        return self.roles.pop(role_id, None) is not None

    async def set_role_rank(self, role_id: int, rank: int, *, audit: AuditEntry) -> None:
        role = self.roles[role_id]
        self.roles[role_id] = PermissionRole(
            id=role.id,
            slug=role.slug,
            guild_id=role.guild_id,
            builtin_key=role.builtin_key,
            rank=rank,
            protected=role.protected,
            includes=role.includes,
            excludes=role.excludes,
            includes_roles=role.includes_roles,
        )
        self.audit_entries.append(audit)

    async def set_role_pattern(self, role_id, pattern, mode, *, added_by_account_id, audit) -> None:
        role = self.roles[role_id]
        includes = (*role.includes, pattern) if mode == PatternMode.INCLUDE else role.includes
        excludes = (*role.excludes, pattern) if mode == PatternMode.EXCLUDE else role.excludes
        self.roles[role_id] = PermissionRole(
            id=role.id,
            slug=role.slug,
            guild_id=role.guild_id,
            builtin_key=role.builtin_key,
            rank=role.rank,
            protected=role.protected,
            includes=includes,
            excludes=excludes,
            includes_roles=role.includes_roles,
        )
        self.audit_entries.append(audit)

    async def remove_role_pattern(self, role_id: int, pattern: str, *, audit: AuditEntry) -> bool:
        self.audit_entries.append(audit)
        return True

    async def add_role_include(self, role_id, included_role_id, *, added_by_account_id, audit) -> None:
        role = self.roles[role_id]
        self.roles[role_id] = PermissionRole(
            id=role.id,
            slug=role.slug,
            guild_id=role.guild_id,
            builtin_key=role.builtin_key,
            rank=role.rank,
            protected=role.protected,
            includes=role.includes,
            excludes=role.excludes,
            includes_roles=(*role.includes_roles, included_role_id),
        )
        self.audit_entries.append(audit)

    async def remove_role_include(self, role_id: int, included_role_id: int, *, audit: AuditEntry) -> bool:
        self.audit_entries.append(audit)
        return True

    async def assign_role(self, role_id, *, audit, **kwargs) -> None:
        self._next_id += 1
        self.assignments.append(
            PermissionRoleAssignment(
                id=self._next_id,
                role_id=role_id,
                role_slug=self.roles[role_id].slug,
                subject_account_id=kwargs["subject_account_id"],
                subject_role_id=kwargs["subject_role_id"],
                scope_guild_id=kwargs["scope_guild_id"],
            )
        )
        self.audit_entries.append(audit)

    async def unassign_role(self, role_id, *, subject_account_id, subject_role_id, scope_guild_id, audit) -> bool:
        self.audit_entries.append(audit)
        return True

    async def list_audit(
        self, *, filters: AuditFilters = ALL_AUDIT, selector: PageSelector = FIRST_PAGE, page_size: int = 20
    ) -> Page[PermissionAuditEntry]:
        return offset_page((), offset=selector.offset, page_size=page_size)


class FakePermissionUnitOfWork(FakeUnitOfWork[FakeStore]):
    @property
    def permissions(self) -> FakeStore:
        return self.state

    @property
    def permission_admin(self) -> FakeStore:
        return self.state


def _copy_store(store: FakeStore) -> FakeStore:
    copied = FakeStore()
    copied.roles = {key: dataclasses.replace(role) for key, role in store.roles.items()}
    copied.rules = [dataclasses.replace(rule) for rule in store.rules]
    copied.assignments = [dataclasses.replace(assignment) for assignment in store.assignments]
    copied.audit_entries = list(store.audit_entries)
    copied._next_id = store._next_id
    return copied


def stored(
    *, roles: tuple[PermissionRole, ...] = (), rules: tuple[PermissionGrant, ...] = ()
) -> CommittedState[FakeStore]:
    return CommittedState(FakeStore(roles=roles, rules=rules), clone=_copy_store)


def admin(store: CommittedState[FakeStore]) -> partial[PermissionAdministrationService]:
    factory = partial(FakePermissionUnitOfWork, store)
    return partial(PermissionAdministrationService, PermissionService(uow_factory=factory), uow_factory=factory)


def granted(*patterns: str, account_id: int = 7) -> tuple[PermissionGrant, ...]:
    return tuple(
        PermissionGrant(id=index + 1, pattern=pattern, effect=int(Effect.ALLOW), subject_account_id=account_id)
        for index, pattern in enumerate(patterns)
    )


class TestAuthorityBoundary:
    async def test_a_held_pattern_can_be_granted(self) -> None:
        store = stored(rules=granted("perm.grant.global", "build.**"))
        service = admin(store)
        actor = await service(actor=UserActor(account_id=7, guild_id=GUILD)).resolve_actor()

        await service(actor=actor).grant(
            pattern="build.submission.approve", scope_guild_id=None, subject=AccountGrantSubject(8)
        )

        assert any(rule.subject_account_id == 8 for rule in store.value.rules)

    async def test_a_pattern_beyond_the_actor_is_refused(self) -> None:
        store = stored(rules=granted("perm.grant.global", "build.**"))
        service = admin(store)
        actor = await service(actor=UserActor(account_id=7, guild_id=GUILD)).resolve_actor()

        with pytest.raises(PermissionAuthorityError, match="outside your authority"):
            await service(actor=actor).grant(
                pattern="bot.tree.sync", scope_guild_id=None, subject=AccountGrantSubject(8)
            )


class TestGuildDelegation:
    async def test_a_guild_granter_cannot_reach_a_global_node(self) -> None:
        """Check the administration service refuses a global capability in a guild-scoped grant."""
        store = stored(rules=granted("perm.grant.guild", "settings.**", "build.**"))
        service = admin(store)
        actor = await service(actor=UserActor(account_id=7, guild_id=GUILD)).resolve_actor()

        with pytest.raises(PermissionAuthorityError, match="not this server's to grant"):
            await service(actor=actor).grant(pattern="build.**", scope_guild_id=GUILD, subject=AccountGrantSubject(8))


class TestForbid:
    async def test_forbid_is_owner_only(self) -> None:
        store = stored(rules=granted("**"))
        service = admin(store)
        actor = await service(actor=UserActor(account_id=7)).resolve_actor()

        with pytest.raises(PermissionAuthorityError, match="owner"):
            await service(actor=actor).grant(
                pattern="build.**",
                effect=Effect.FORBID,
                scope_guild_id=None,
                reason="abuse",
                subject=AccountGrantSubject(8),
            )


class TestRankGate:
    async def test_a_peer_role_cannot_be_managed(self) -> None:
        """Holding the management permission does not allow editing a role at the actor's own rank."""
        store = stored(
            roles=(
                PermissionRole(id=50, slug="moderator", guild_id=GUILD, builtin_key=None, rank=60, protected=False),
            ),
            rules=granted("**", "role.definition.manage_guild"),
        )
        service = admin(store)
        store.value.assignments.append(
            PermissionRoleAssignment(
                id=1, role_id=50, role_slug="moderator", subject_account_id=7, scope_guild_id=GUILD
            )
        )
        actor = await service(actor=UserActor(account_id=7, guild_id=GUILD)).resolve_actor()

        with pytest.raises(PermissionRankError, match="at or above"):
            await service(actor=actor).set_rank(
                await service(actor=UserActor(discord_user_id=1, is_bot_owner=True)).role("moderator", guild_id=GUILD),
                10,
            )


class TestRoles:
    async def test_composition_cycles_are_refused_at_write_time(self) -> None:
        store = stored(
            roles=(
                PermissionRole(
                    id=50, slug="a", guild_id=None, builtin_key=None, rank=10, protected=False, includes_roles=(51,)
                ),
                PermissionRole(id=51, slug="b", guild_id=None, builtin_key=None, rank=10, protected=False),
            ),
            rules=granted("**", "role.definition.manage"),
        )
        service = admin(store)
        actor = await service(actor=UserActor(account_id=1, is_bot_owner=True)).resolve_actor()

        with pytest.raises(ConflictError, match="cycle"):
            await service(actor=actor).add_include(
                await service(actor=UserActor(discord_user_id=1, is_bot_owner=True)).role("b"),
                await service(actor=UserActor(discord_user_id=1, is_bot_owner=True)).role("a"),
            )


class TestLastGranter:
    async def test_the_last_global_granter_cannot_be_revoked(self) -> None:
        """Preserve a stored holder of global grant authority."""
        store = stored(rules=granted("perm.grant.global"))
        service = admin(store)
        actor = await service(actor=UserActor(account_id=7)).resolve_actor()

        with pytest.raises(ConflictError, match="last holder"):
            await service(actor=actor).revoke(pattern="perm.grant.global", subject=AccountGrantSubject(7))


async def test_grant_records_an_audit_entry() -> None:
    store = stored(rules=granted("**"))
    service = admin(store)
    actor = await service(actor=UserActor(account_id=7, guild_id=GUILD)).resolve_actor()

    await service(actor=actor).grant(
        pattern="settings.server.edit",
        scope_guild_id=None,
        expires_at=Instant.from_utc(2030, 1, 1),
        reason="event weekend",
        subject=AccountGrantSubject(8),
    )

    assert [entry.action for entry in store.value.audit_entries] == ["grant"]
    assert store.value.audit_entries[0].reason == "event weekend"


# P11 checks sequences as well as individual edits: composition can expose a capability
# indirectly through another role, so each accepted step must preserve the authority bound.

"""Give the actor a starting rank independently of the two roles being edited."""


class TestGuildScopePatterns:
    @pytest.mark.parametrize(
        "pattern",
        [
            "settings.**",  # includes global runtime settings
            "settings.runtime.edit",
            "build.**",  # reaches global nodes
            "**",  # reaches everything
            "@destructive",  # spans both scopes
            "perm.grant.*",  # perm.grant.global is global
            "nonsense.**",  # reaches nothing at all
            "not a pattern",
        ],
    )
    def test_anything_reaching_a_global_node_is_refused(self, pattern: str) -> None:
        service = admin(stored())

        assert not service(actor=TEST_WORKER.effective)._is_delegable_by_guild_admin(pattern)
