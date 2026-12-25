"""Permission administration wire representations.

Discord IDs are decimal strings to avoid JavaScript rounding. Accounts are named by
their public ID; an account merged away since a row was written reads as null.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from squid.api.v1.schemas.settings import DiscordRoleDetail
from squid.core.permissions.application.administration import RoleAccess, subject_of
from squid.core.permissions.application.changes import ChangePreview
from squid.core.permissions.domain import Decision, Default, Effect, NodeScope, PermissionNode, Reason
from squid.core.permissions.domain.models import (
    AccountGrantSubject,
    AuditAction,
    AuditSubjectKind,
    ExternalRoleGrantSubject,
    GrantSubject,
    Tag,
)
from squid.core.permissions.domain.resolution import LossReason, Origin
from squid.core.permissions.models import (
    PermissionAuditEntry,
    PermissionGrant,
    PermissionRoleAssignment,
)
from squid.core.settings.application.discord import DiscordGuild
from squid.core.snowflake import SNOWFLAKE_PATTERN, Snowflake

# Requests must send text: a client may already have rounded a number, and the rule would
# then apply to the wrong guild or role.
SnowflakeText = Annotated[str, Field(pattern=SNOWFLAKE_PATTERN)]
EffectName = Literal["allow", "deny", "forbid"]
_EFFECTS: Mapping[int, EffectName] = {
    int(Effect.ALLOW): "allow",
    int(Effect.DENY): "deny",
    int(Effect.FORBID): "forbid",
}
_ORIGINS: Mapping[Origin, Literal["guild_admin_bridge", "role", "discord_role_grant", "account_grant"]] = {
    Origin.GUILD_ADMIN_BRIDGE: "guild_admin_bridge",
    Origin.ROLE: "role",
    Origin.DISCORD_ROLE_GRANT: "discord_role_grant",
    Origin.ACCOUNT_GRANT: "account_grant",
}


class PermissionNodeDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    scope: NodeScope
    description: str
    default_allowed: bool
    tags: list[Tag]


class PermissionDomainDetail(BaseModel):
    """The nodes under one first name segment, such as `build`."""

    model_config = ConfigDict(extra="forbid")

    domain: str
    nodes: list[PermissionNodeDetail]

    @classmethod
    def catalogue(cls, nodes: Sequence[PermissionNode]) -> list[Self]:
        ordered = sorted(nodes, key=lambda node: node.name)
        return [
            cls(
                domain=domain,
                nodes=[
                    PermissionNodeDetail(
                        name=node.name,
                        scope=node.scope,
                        description=node.description.resolve(),
                        default_allowed=node.default is Default.ALLOW,
                        tags=sorted(node.tags),
                    )
                    for node in members
                ],
            )
            for domain, members in groupby(ordered, key=lambda node: node.segments[0])
        ]


class AccountRef(BaseModel):
    """An account as staff see it, named even when its profile is hidden."""

    model_config = ConfigDict(extra="forbid")

    account_id: UUID
    name: str | None


@dataclass(frozen=True, slots=True)
class SubjectNames:
    """Names for the accounts, servers and Discord roles in one response."""

    accounts: Mapping[int, AccountRef]
    guilds: Mapping[int, DiscordGuild]

    def account(self, account_id: int | None) -> AccountRef | None:
        return None if account_id is None else self.accounts.get(account_id)

    def guild(self, guild_id: int | None) -> str | None:
        guild = None if guild_id is None else self.guilds.get(guild_id)
        return None if guild is None else guild.name

    def discord_role(self, guild_id: int, role_id: int) -> str | None:
        guild = self.guilds.get(guild_id)
        return None if guild is None else next((role.name for role in guild.roles if role.id == role_id), None)

    def subject(self, subject: GrantSubject) -> SubjectDetail:
        if isinstance(subject, AccountGrantSubject):
            account = self.account(subject.account_id)
            return AccountSubject(
                account_id=None if account is None else account.account_id,
                name=None if account is None else account.name,
            )
        return DiscordRoleSubject(
            guild_id=subject.guild_id,
            guild_name=self.guild(subject.guild_id),
            discord_role_id=subject.discord_role_id,
            name=self.discord_role(subject.guild_id, subject.discord_role_id),
        )


class AccountSubject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["account"] = "account"
    account_id: UUID | None
    """Null when the account was merged away after the row was written."""
    name: str | None


class DiscordRoleSubject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["discord_role"] = "discord_role"
    guild_id: Snowflake
    guild_name: str | None
    """Null, like `name`, when Discord cannot say."""
    discord_role_id: Snowflake
    name: str | None


type SubjectDetail = Annotated[AccountSubject | DiscordRoleSubject, Field(discriminator="kind")]


class GrantDetail(BaseModel):
    """A stored allow, deny or forbid rule."""

    model_config = ConfigDict(extra="forbid")

    id: int
    subject: SubjectDetail
    pattern: str
    effect: EffectName
    scope_guild_id: Snowflake | None
    """The guild the rule applies in, or null for everywhere."""
    scope_guild_name: str | None
    expires_at: datetime | None
    granted_at: datetime
    granted_by: AccountRef | None
    reason: str | None

    @classmethod
    def of(cls, grant: PermissionGrant, names: SubjectNames) -> Self:
        return cls(
            id=grant.id,
            subject=names.subject(subject_of(grant)),
            pattern=grant.pattern,
            effect=_EFFECTS[grant.effect],
            scope_guild_id=grant.scope_guild_id,
            scope_guild_name=names.guild(grant.scope_guild_id),
            expires_at=None if grant.expires_at is None else grant.expires_at.to_stdlib(),
            granted_at=grant.granted_at.to_stdlib(),
            granted_by=names.account(grant.granted_by_account_id),
            reason=grant.reason,
        )


class AssignmentDetail(BaseModel):
    """A permission role given to an account or to everyone holding a Discord role."""

    model_config = ConfigDict(extra="forbid")

    id: int
    role_id: int
    subject: SubjectDetail
    scope_guild_id: Snowflake | None
    scope_guild_name: str | None
    expires_at: datetime | None
    granted_at: datetime
    granted_by: AccountRef | None
    reason: str | None

    @classmethod
    def of(cls, assignment: PermissionRoleAssignment, names: SubjectNames) -> Self:
        return cls(
            id=assignment.id,
            role_id=assignment.role_id,
            subject=names.subject(subject_of(assignment)),
            scope_guild_id=assignment.scope_guild_id,
            scope_guild_name=names.guild(assignment.scope_guild_id),
            expires_at=None if assignment.expires_at is None else assignment.expires_at.to_stdlib(),
            granted_at=assignment.granted_at.to_stdlib(),
            granted_by=names.account(assignment.granted_by_account_id),
            reason=assignment.reason,
        )


class RoleDetail(BaseModel):
    """A bundle of patterns. Rank decides who may manage it, never which rule wins."""

    model_config = ConfigDict(extra="forbid")

    id: int
    slug: str
    name: str
    description: str | None
    guild_id: Snowflake | None
    """The guild that owns the role, or null for a global role."""
    rank: int
    builtin: bool
    protected: bool
    """Only the bot owner may restructure a protected role."""
    includes: list[str]
    """Patterns the role includes. A built-in role's own come from code and cannot be removed."""
    excludes: list[str]
    included_role_ids: list[int]
    permissions: list[str]
    """Every current permission the role allows, with included roles and exclusions applied."""
    can_manage: bool
    can_assign: bool

    @classmethod
    def of(cls, access: RoleAccess) -> Self:
        role = access.role
        return cls(
            id=role.id,
            slug=role.slug,
            name=role.name,
            description=role.description,
            guild_id=role.guild_id,
            rank=role.rank,
            builtin=role.builtin_key is not None,
            protected=role.protected,
            includes=list(access.includes),
            excludes=list(access.excludes),
            included_role_ids=list(role.includes_roles),
            permissions=list(access.permissions),
            can_manage=access.can_manage,
            can_assign=access.can_assign,
        )


class AuditEntryDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    at: datetime
    action: AuditAction
    actor: AccountRef | None
    subject: SubjectDetail | None
    pattern: str | None
    role_id: int | None
    role_slug: str | None
    """Recorded with the entry, so a deleted role can still be named."""
    other_role_slug: str | None
    """The role that was included in this one, or no longer is."""
    scope_guild_id: Snowflake | None
    scope_guild_name: str | None
    effect: EffectName | None
    expires_at: datetime | None
    reason: str | None

    @classmethod
    def of(cls, entry: PermissionAuditEntry, names: SubjectNames) -> Self:
        details = entry.details or {}
        slug, other = details.get("slug"), details.get("included")
        subject = audit_subject(entry)
        return cls(
            id=entry.id,
            at=entry.at.to_stdlib(),
            action=AuditAction(entry.action),
            actor=names.account(entry.actor_account_id),
            subject=None if subject is None else names.subject(subject),
            pattern=entry.pattern,
            role_id=entry.role_id,
            role_slug=slug if isinstance(slug, str) else None,
            other_role_slug=other if isinstance(other, str) else None,
            scope_guild_id=entry.scope_guild_id,
            scope_guild_name=names.guild(entry.scope_guild_id),
            effect=None if entry.effect is None else _EFFECTS.get(entry.effect),
            expires_at=None if entry.expires_at is None else entry.expires_at.to_stdlib(),
            reason=entry.reason,
        )


def audit_subject(entry: PermissionAuditEntry) -> GrantSubject | None:
    """Return who an entry is about, or None for a change to a role itself."""
    if entry.subject_id is None:
        return None
    if entry.subject_kind == AuditSubjectKind.ACCOUNT:
        return AccountGrantSubject(entry.subject_id)
    if entry.subject_guild_id is None:
        return None
    return ExternalRoleGrantSubject(guild_id=entry.subject_guild_id, discord_role_id=entry.subject_id)


class RuleDetail(BaseModel):
    """One step of a decision's trace."""

    model_config = ConfigDict(extra="forbid")

    pattern: str
    effect: EffectName
    origin: Literal["guild_admin_bridge", "role", "discord_role_grant", "account_grant"]
    """How the subject holds the rule."""
    role_id: int | None
    """The permission role that gave the rule, if any."""
    discord_role_id: Snowflake | None
    """The Discord role the subject holds it through, if any."""
    scope_guild_id: Snowflake | None
    decisive: bool
    lost_on: LossReason | None


class DecisionDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node: str
    allowed: bool
    reason: Reason
    trace: list[RuleDetail]

    @classmethod
    def of(cls, decision: Decision) -> Self:
        return cls(
            node=decision.node,
            allowed=decision.allowed,
            reason=decision.reason,
            trace=[
                RuleDetail(
                    pattern=str(step.rule.pattern),
                    effect=_EFFECTS[int(step.rule.effect)],
                    origin=_ORIGINS[step.rule.origin],
                    role_id=step.rule.role_id,
                    discord_role_id=step.rule.discord_role_id,
                    scope_guild_id=step.rule.scope_guild_id,
                    decisive=step.decisive,
                    lost_on=step.lost_on,
                )
                for step in decision.trace
            ],
        )


class HolderDetail(BaseModel):
    """Someone a stored rule or role allows or denies a permission."""

    model_config = ConfigDict(extra="forbid")

    subject: SubjectDetail
    guild_id: Snowflake | None
    """Where this applies, or null for an account outside any server, as on the website."""
    guild_name: str | None
    decision: DecisionDetail


class ServerDetail(BaseModel):
    """A Discord server permissions can concern."""

    model_config = ConfigDict(extra="forbid")

    guild_id: Snowflake
    name: str | None
    home: bool
    roles: list[DiscordRoleDetail]
    """The server's roles, highest first. Empty when Discord cannot say."""


class EffectDetail(BaseModel):
    """What a group of changes does to one subject in one place."""

    model_config = ConfigDict(extra="forbid")

    subject: SubjectDetail
    guild_id: Snowflake | None
    guild_name: str | None
    gained: list[str]
    lost: list[str]
    kept: list[DecisionDetail]
    """Permissions that lose a rule allowing them but stay allowed."""


class ChangePreviewDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int
    """Send this back to save exactly what was previewed."""
    subjects: list[SubjectDetail]
    effects: list[EffectDetail]
    memberships_known: bool
    """False when Discord could not say which roles the account holds."""

    @classmethod
    def of(cls, preview: ChangePreview, names: SubjectNames) -> Self:
        return cls(
            revision=preview.revision,
            subjects=[names.subject(subject) for subject in preview.subjects],
            effects=[
                EffectDetail(
                    subject=names.subject(effect.context.subject),
                    guild_id=effect.context.guild_id,
                    guild_name=names.guild(effect.context.guild_id),
                    gained=list(effect.gained),
                    lost=list(effect.lost),
                    kept=[DecisionDetail.of(decision) for decision in effect.kept],
                )
                for effect in preview.effects
            ],
            memberships_known=preview.memberships_known,
        )


# Requests


class AccountSubjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["account"]
    account_id: UUID


class DiscordRoleSubjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["discord_role"]
    guild_id: SnowflakeText
    discord_role_id: SnowflakeText


type SubjectRequest = Annotated[AccountSubjectRequest | DiscordRoleSubjectRequest, Field(discriminator="kind")]


class GrantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: SubjectRequest
    pattern: str = Field(min_length=1, max_length=200)
    effect: EffectName = "allow"
    scope_guild_id: SnowflakeText | None = None
    expires_at: AwareDatetime | None = None
    reason: str | None = Field(default=None, max_length=500)
    """Required for `forbid`, which only the bot owner may write."""


class RoleCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    guild_id: SnowflakeText | None = None
    rank: int = Field(default=0, ge=0)


class RoleRankRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rank: int = Field(ge=0)


class RolePatternRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pattern: str = Field(min_length=1, max_length=200)
    mode: Literal["include", "exclude"] = "include"


class AssignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_id: int
    subject: SubjectRequest
    scope_guild_id: SnowflakeText | None = None
    expires_at: AwareDatetime | None = None
    reason: str | None = Field(default=None, max_length=500)


class GrantChange(GrantRequest):
    kind: Literal["grant"]


class RevokeChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["revoke"]
    subject: SubjectRequest
    pattern: str = Field(min_length=1, max_length=200)
    scope_guild_id: SnowflakeText | None = None


class AssignChange(AssignmentRequest):
    kind: Literal["assign"]


class UnassignChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["unassign"]
    subject: SubjectRequest
    role_id: int
    scope_guild_id: SnowflakeText | None = None


class RolePatternChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["role_pattern"]
    role_id: int
    pattern: str = Field(min_length=1, max_length=200)
    mode: Literal["include", "exclude"] | None
    """Null removes the pattern from the role."""


class RoleIncludeChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["role_include"]
    role_id: int
    other_role_id: int
    included: bool
    """False stops including the other role."""


class RoleRankChange(RoleRankRequest):
    kind: Literal["role_rank"]
    role_id: int


class RoleDeleteChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["role_delete"]
    role_id: int


type ChangeRequest = Annotated[
    GrantChange
    | RevokeChange
    | AssignChange
    | UnassignChange
    | RolePatternChange
    | RoleIncludeChange
    | RoleRankChange
    | RoleDeleteChange,
    Field(discriminator="kind"),
]


class ChangePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changes: list[ChangeRequest] = Field(min_length=1, max_length=50)
    guild_id: SnowflakeText | None = None
    """Also check a single account with its roles in this server."""


class ChangesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changes: list[ChangeRequest] = Field(min_length=1, max_length=50)
    revision: int
    """The revision the changes were previewed at."""
