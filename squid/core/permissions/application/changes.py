"""Changes to permissions that are previewed and saved together."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from whenever import Instant

from squid.core.permissions.domain import Decision, Effect
from squid.core.permissions.domain.models import GrantSubject, PatternMode
from squid.core.permissions.models import PermissionRole

if TYPE_CHECKING:
    from squid.core.permissions.application.administration import PermissionAdministrationService


class PermissionChange(Protocol):
    """One step of a group of changes, checked by the administration service when applied."""

    @property
    def subject(self) -> GrantSubject | None:
        """Whose access changes, or None when it is everyone holding `role_id`."""
        ...

    @property
    def role_id(self) -> int | None: ...

    @property
    def scope_guild_id(self) -> int | None: ...

    async def apply(self, admin: PermissionAdministrationService) -> None: ...


@dataclass(frozen=True, slots=True)
class SetGrant:
    """Allow, deny or forbid a pattern, replacing the subject's rule for that pattern and scope."""

    subject: GrantSubject
    pattern: str
    effect: Effect = Effect.ALLOW
    scope_guild_id: int | None = None
    expires_at: Instant | None = None
    reason: str | None = None
    role_id: None = None

    async def apply(self, admin: PermissionAdministrationService) -> None:
        await admin.grant(
            subject=self.subject,
            pattern=self.pattern,
            effect=self.effect,
            scope_guild_id=self.scope_guild_id,
            expires_at=self.expires_at,
            reason=self.reason,
        )


@dataclass(frozen=True, slots=True)
class RemoveGrant:
    subject: GrantSubject
    pattern: str
    scope_guild_id: int | None = None
    role_id: None = None

    async def apply(self, admin: PermissionAdministrationService) -> None:
        await admin.revoke(subject=self.subject, pattern=self.pattern, scope_guild_id=self.scope_guild_id)


@dataclass(frozen=True, slots=True)
class AssignRole:
    """Give a role, replacing the expiry and reason when the subject already has it in this scope."""

    subject: GrantSubject
    role_id: int
    scope_guild_id: int | None = None
    expires_at: Instant | None = None
    reason: str | None = None

    async def apply(self, admin: PermissionAdministrationService) -> None:
        await admin.assign(
            await admin.role_by_id(self.role_id),
            subject=self.subject,
            scope_guild_id=self.scope_guild_id,
            expires_at=self.expires_at,
            reason=self.reason,
        )


@dataclass(frozen=True, slots=True)
class UnassignRole:
    subject: GrantSubject
    role_id: int
    scope_guild_id: int | None = None

    async def apply(self, admin: PermissionAdministrationService) -> None:
        await admin.unassign(
            await admin.role_by_id(self.role_id), subject=self.subject, scope_guild_id=self.scope_guild_id
        )


@dataclass(frozen=True, slots=True)
class SetRolePattern:
    """Include or exclude a pattern, or remove it from the role when `mode` is None."""

    role_id: int
    pattern: str
    mode: PatternMode | None
    subject: None = None
    scope_guild_id: None = None

    async def apply(self, admin: PermissionAdministrationService) -> None:
        role = await admin.role_by_id(self.role_id)
        if self.mode is None:
            await admin.remove_pattern(role, self.pattern)
        else:
            await admin.add_pattern(role, self.pattern, mode=self.mode)


@dataclass(frozen=True, slots=True)
class SetRoleInclude:
    """Include another role's permissions in a role, or stop including them."""

    role_id: int
    other_id: int
    included: bool
    subject: None = None
    scope_guild_id: None = None

    async def apply(self, admin: PermissionAdministrationService) -> None:
        role = await admin.role_by_id(self.role_id)
        other = await admin.role_by_id(self.other_id)
        if self.included:
            await admin.add_include(role, other)
        else:
            await admin.remove_include(role, other)


@dataclass(frozen=True, slots=True)
class SetRoleRank:
    role_id: int
    rank: int
    subject: None = None
    scope_guild_id: None = None

    async def apply(self, admin: PermissionAdministrationService) -> None:
        await admin.set_rank(await admin.role_by_id(self.role_id), self.rank)


@dataclass(frozen=True, slots=True)
class DeleteRole:
    role_id: int
    subject: None = None
    scope_guild_id: None = None

    async def apply(self, admin: PermissionAdministrationService) -> None:
        await admin.delete_role(await admin.role_by_id(self.role_id))


@dataclass(frozen=True, slots=True)
class SubjectContext:
    """A subject checked in one guild, or outside any guild as the website checks accounts."""

    subject: GrantSubject
    guild_id: int | None


@dataclass(frozen=True, slots=True)
class AccessEffect:
    """What a group of changes does to one subject in one place."""

    context: SubjectContext
    gained: tuple[str, ...]
    lost: tuple[str, ...]
    kept: tuple[Decision, ...]
    """Permissions that lose a rule allowing them but stay allowed."""

    @classmethod
    def between(cls, context: SubjectContext, before: Sequence[Decision], after: Sequence[Decision]) -> AccessEffect:
        """Compare decisions for the same permissions in the same order."""
        pairs = list(zip(before, after, strict=True))
        return cls(
            context,
            gained=tuple(new.node for old, new in pairs if new.allowed and not old.allowed),
            lost=tuple(new.node for old, new in pairs if old.allowed and not new.allowed),
            kept=tuple(new for old, new in pairs if old.allowed and new.allowed and _lost_a_rule(old, new)),
        )

    @property
    def is_empty(self) -> bool:
        return not (self.gained or self.lost or self.kept)


def _lost_a_rule(before: Decision, after: Decision) -> bool:
    """Whether a rule that allowed the permission is gone, even one that was not deciding."""

    def allowing(decision: Decision) -> set[tuple[object, ...]]:
        # An edited expiry leaves the same rule in place.
        return {
            (step.rule.source, step.rule.via, step.rule.pattern, step.rule.scope_guild_id)
            for step in decision.trace
            if step.rule.effect is Effect.ALLOW
        }

    return not allowing(before) <= allowing(after)


@dataclass(frozen=True, slots=True)
class ChangePreview:
    revision: int
    """The permission revision previewed. Saving with it refuses to act on anything newer."""
    effects: tuple[AccessEffect, ...]
    subjects: frozenset[GrantSubject]
    """Everyone the changes concern, including those whose access stays the same."""
    memberships_known: bool
    """False when Discord could not say which roles an account holds."""


def roles_reaching(role_ids: Iterable[int], roles: Sequence[PermissionRole]) -> frozenset[int]:
    """Return the roles together with every role that includes them, directly or not."""
    parents: Mapping[int, set[int]] = {role.id: set() for role in roles}
    for role in roles:
        for included in role.includes_roles:
            parents.get(included, set()).add(role.id)
    found: set[int] = set()
    frontier = list(role_ids)
    while frontier:
        current = frontier.pop()
        if current not in found:
            found.add(current)
            frontier.extend(parents.get(current, ()))
    return frozenset(found)
