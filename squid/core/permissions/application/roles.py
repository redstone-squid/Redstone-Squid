"""Convert one bound database snapshot into permission resolver inputs.

Database patterns and integer IDs become parsed selectors, role keys, and rules
here. Stored rows remain separate from the caller's mutable Discord membership.
"""

from collections.abc import Iterable

from whenever import Instant

from squid.core.actors import UserActor
from squid.core.permissions.application.ports import SubjectRecords
from squid.core.permissions.domain import (
    BUILTIN_ROLES_BY_KEY,
    BuiltinRoleKeys,
    Catalogue,
    Effect,
    Origin,
    Pattern,
    RoleGraph,
    RoleSpec,
    Rule,
    SubjectKind,
    rules_from_role,
)
from squid.core.permissions.models import PermissionGrant, PermissionRole


class PermissionRuleSnapshot:
    """Select direct, assigned, and bridge rules for the snapshot's bound subject."""

    def __init__(self, records: SubjectRecords, *, catalogue: Catalogue) -> None:
        """Convert stored grants and role assignments into rules, including the guild-admin bridge."""
        self._records = records
        self.epoch = records.epoch
        graph = RoleGraph(self.role_specs(records.roles), catalogue=catalogue)
        rules = [self._grant_rule(grant) for grant in records.grants]
        rules.extend(self._assignment_rules(graph))

        # Discord's Manage Server bridge contributes both rules and management rank.
        subject = records.subject
        self._bridge_id: int | None = None
        if isinstance(subject, UserActor) and subject.discord_guild_admin and subject.guild_id is not None:
            self._bridge_id = next(
                (role.id for role in records.roles if role.builtin_key == BuiltinRoleKeys.GUILD_ADMIN), None
            )
            if self._bridge_id is not None:
                rules.extend(
                    rules_from_role(
                        graph.expand(str(self._bridge_id)),
                        subject_kind=SubjectKind.DISCORD_ROLE,
                        origin=Origin.GUILD_ADMIN_BRIDGE,
                        scope_guild_id=subject.guild_id,
                        source="discord:manage-server",
                        role_id=self._bridge_id,
                    )
                )
        self.rules = tuple(rules)

    def highest_rank(self, now: Instant) -> int:
        """Count live assignments for this subject, including inherited Discord roles."""
        subject = self._records.subject
        held = {
            assignment.role_id
            for assignment in self._records.assignments
            if (assignment.expires_at is None or assignment.expires_at > now)
            and assignment.scope_guild_id in (None, subject.guild_id)
        }
        if self._bridge_id is not None:
            held.add(self._bridge_id)
        return max((role.rank for role in self._records.roles if role.id in held), default=0)

    def _assignment_rules(self, graph: RoleGraph) -> list[Rule]:
        slugs = {str(role.id): role.slug for role in self._records.roles}
        rules: list[Rule] = []
        for assignment in self._records.assignments:
            key = str(assignment.role_id)
            by_account = assignment.subject_account_id is not None
            rules.extend(
                rules_from_role(
                    graph.expand(key),
                    subject_kind=SubjectKind.ACCOUNT if by_account else SubjectKind.DISCORD_ROLE,
                    origin=Origin.ROLE,
                    scope_guild_id=assignment.scope_guild_id,
                    expires_at=assignment.expires_at,
                    source=f"role:{slugs.get(key, key)}",
                    via=None if by_account else f"discord-role:{assignment.subject_role_id}",
                    role_id=assignment.role_id,
                    discord_role_id=assignment.subject_role_id,
                )
            )
        return rules

    @staticmethod
    def _grant_rule(record: PermissionGrant) -> Rule:
        by_account = record.subject_account_id is not None
        return Rule(
            pattern=Pattern.parse(record.pattern),
            effect=Effect(record.effect),
            subject_kind=SubjectKind.ACCOUNT if by_account else SubjectKind.DISCORD_ROLE,
            origin=Origin.ACCOUNT_GRANT if by_account else Origin.DISCORD_ROLE_GRANT,
            scope_guild_id=record.scope_guild_id,
            expires_at=record.expires_at,
            source=f"account:{record.subject_account_id}" if by_account else f"discord-role:{record.subject_role_id}",
            discord_role_id=record.subject_role_id,
        )

    @staticmethod
    def role_specs(roles: Iterable[PermissionRole]) -> dict[str, RoleSpec]:
        """Combine stored role patterns with code-defined built-in patterns.

        Stored patterns extend built-ins, but cannot override their code-defined
        exclusions. Exclusions apply after the union, preserving the built-in limits
        on destructive and bot-wide permissions.
        """
        specs: dict[str, RoleSpec] = {}
        for role in roles:
            includes = [Pattern.parse(pattern) for pattern in role.includes]
            excludes = [Pattern.parse(pattern) for pattern in role.excludes]
            builtin = BUILTIN_ROLES_BY_KEY.get(role.builtin_key or "")
            if builtin is not None:
                includes = [*builtin.includes, *includes]
                excludes = [*builtin.excludes, *excludes]
            specs[str(role.id)] = RoleSpec(
                key=str(role.id),
                includes=tuple(dict.fromkeys(includes)),
                excludes=tuple(dict.fromkeys(excludes)),
                includes_roles=tuple(str(edge) for edge in role.includes_roles),
            )
        return specs
