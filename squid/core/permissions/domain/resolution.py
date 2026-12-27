"""Decide whether a caller may use a permission, and explain the decision.

A permission node names one capability, such as `settings.server.edit`. The
catalogue defines the known nodes and their defaults. A subject describes the
caller: their account, Discord roles, and the guild where the check happens.
Rules select nodes with patterns and request an allow, deny, or forbid result.
PermissionService loads the subject's grants and expands permission roles into
these rules before calling this module; the resolver does no database reads.

Resolution follows these steps:

1. The bot owner is allowed every known node without consulting rules.
2. Discard rules that have expired, belong to another guild, or do not match the
   node. Guild-scoped rules also cannot apply to global capabilities.
3. Any remaining `FORBID` denies the node, regardless of other rules.
4. Otherwise choose the highest-ranked matching rule. If none remain, use the
   node's catalogue default.

Allow and deny rules are compared in this order; later factors break ties only:

- Pattern specificity: an exact permission outranks a broad wildcard. The full
  ordering, including tag selectors, is defined by `Pattern.specificity`.
- Scope: a rule for this guild outranks an unscoped rule.
- Subject: a rule attached to an account outranks one attached to a Discord role.
- Origin: a direct account grant outranks a direct Discord-role grant, then a
  permission-role assignment, then the Discord Manage Server bridge.
- Effect: deny wins if all preceding factors tie.

For example, denying `settings.**` and allowing `settings.server.edit` permits
that one action: specificity is compared before effect. A matching forbid would
still reject it, except for the bot owner. Permission-role management rank
controls who can edit a role; it does not influence this decision.

The returned Decision includes a trace of the rules used to reach the answer.
`/perm can` renders that trace, so permission checks and their explanations share
one implementation.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from typing import Literal, NamedTuple, Protocol

from whenever import Instant

from squid.core.errors import InvalidStateError
from squid.core.permissions.domain.catalogue import CATALOGUE, Catalogue
from squid.core.permissions.domain.matching import Pattern
from squid.core.permissions.domain.models import Default, Effect, NodeScope, PermissionNode


class PermissionContext(Protocol):
    """Context supplied alongside already selected account/external-principal rules."""

    @property
    def guild_id(self) -> int | None: ...

    @property
    def is_bot_owner(self) -> bool: ...


type CheckMode = Literal["all", "any"]

MAX_ROLE_DEPTH = 8
"""Maximum roles visited along a composition path, including the starting role."""


class Origin(IntEnum):
    """Where a rule came from, ranked after specificity, scope, and subject.

    Higher values win when those earlier components tie.
    """

    GUILD_ADMIN_BRIDGE = 0
    ROLE = 1
    DISCORD_ROLE_GRANT = 2
    ACCOUNT_GRANT = 3


class SubjectKind(IntEnum):
    """Who a rule is attached to, ranked. Higher wins a tie."""

    DISCORD_ROLE = 0
    ACCOUNT = 1


class Reason(StrEnum):
    """Why a decision came out the way it did."""

    CREDENTIAL = "credential"
    OWNER = "owner"
    FORBIDDEN = "forbidden"
    RULE = "rule"
    DEFAULT = "default"


RANK_COMPONENTS: tuple[LossReason, ...] = ("specificity", "scope", "subject", "origin", "effect")
"""Names of the rank tuple's components, in comparison order, for trace rendering."""

TIE: LossReason = "tie"
"""`TraceStep.lost_on` when a rule tied the winner on every rank component, and so
would have produced the same verdict had it won."""

type LossReason = Literal["specificity", "scope", "subject", "origin", "effect", "tie"]


class Rank(NamedTuple):
    """Lexicographic precedence; larger components win, then stable rule ordering breaks ties."""

    specificity: tuple[int, int, int, int]
    scope: int
    subject: int
    origin: int
    effect: int


@dataclass(frozen=True, slots=True)
class Rule:
    """An allow, deny, or forbid statement already selected for the subject being checked.

    The rule does not carry an account or Discord role ID. PermissionService must
    select the subject's records before constructing it; subject_kind and origin
    describe how it was assigned and determine its precedence.

    `excluded` removes named nodes from this rule's contribution without changing
    its pattern specificity or denying grants from other rules. For example, a role
    including `build.**` and excluding `@destructive` can coexist with a separate
    grant of a destructive build permission.
    """

    pattern: Pattern
    effect: Effect
    subject_kind: SubjectKind = SubjectKind.ACCOUNT
    origin: Origin = Origin.ACCOUNT_GRANT
    scope_guild_id: int | None = None
    expires_at: Instant | None = None
    excluded: frozenset[str] = field(default_factory=frozenset)
    source: str = ""
    via: str | None = None
    role_id: int | None = None
    """The permission role that contributed the rule, if any."""
    discord_role_id: int | None = None
    """The Discord role the subject holds the rule through, if any."""

    def matches(self, node: PermissionNode) -> bool:
        """Match the pattern and exclusions; guild scope and expiry are checked by resolve."""
        return self.pattern.matches(node) and node.name not in self.excluded

    def rank(self) -> Rank:
        """This rule's precedence, compared descending against sibling rules."""
        return Rank(
            self.pattern.specificity,
            1 if self.scope_guild_id is not None else 0,
            int(self.subject_kind),
            int(self.origin),
            1 if self.effect is Effect.DENY else 0,
        )


@dataclass(frozen=True, slots=True)
class TraceStep:
    """A matching rule and its position in the decision trace."""

    rule: Rule
    rank: Rank
    decisive: bool = False
    lost_on: LossReason | None = None
    """Which rank component this rule lost on, `TIE` if it lost only the stable
    tiebreaker, or None on the decisive step itself."""


@dataclass(frozen=True, slots=True)
class Decision:
    """Whether the requested node is allowed, with the reason and supporting rule trace.

    Owner and default decisions need no rules and have an empty trace. Forbids
    short-circuit ordinary ranking, so a forbid trace contains only forbidding rules.
    """

    node: str
    allowed: bool
    reason: Reason
    trace: tuple[TraceStep, ...] = ()

    @property
    def decisive_rule(self) -> Rule | None:
        """The rule that decided this, if a rule did."""
        return next((step.rule for step in self.trace if step.decisive), None)


@dataclass(frozen=True, slots=True)
class PermissionCheck:
    """One evaluation of the requested nodes, including their individual reasons.

    `allowed` applies the requested all-or-any mode. `allowed_nodes` always
    contains every granted node, even when the overall requirement fails.
    """

    decisions: tuple[Decision, ...]
    mode: CheckMode = "all"

    @property
    def allowed(self) -> bool:
        return (
            any(item.allowed for item in self.decisions)
            if self.mode == "any"
            else all(item.allowed for item in self.decisions)
        )

    @property
    def allowed_nodes(self) -> frozenset[str]:
        return frozenset(item.node for item in self.decisions if item.allowed)


@dataclass(frozen=True, slots=True, init=False)
class RoleSpec:
    """A permission role's own patterns and the other permission roles it includes.

    Role composition means including another role's patterns rather than copying
    them. includes_roles holds the keys used to follow those relationships.
    Built-in and user-defined permission roles use the same representation.
    """

    key: str
    includes: tuple[Pattern, ...]
    excludes: tuple[Pattern, ...]
    includes_roles: tuple[str, ...]

    def __init__(
        self,
        key: str,
        includes: Iterable[Pattern | str] = (),
        excludes: Iterable[Pattern | str] = (),
        includes_roles: tuple[str, ...] = (),
    ) -> None:
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "includes", tuple(Pattern.parse(p) if isinstance(p, str) else p for p in includes))
        object.__setattr__(self, "excludes", tuple(Pattern.parse(p) if isinstance(p, str) else p for p in excludes))
        object.__setattr__(self, "includes_roles", includes_roles)


@dataclass(frozen=True, slots=True)
class RoleExpansion:
    """What a role contributes once composition and subtraction are applied."""

    includes: frozenset[Pattern]
    excluded: frozenset[str]


class RoleGraphError(InvalidStateError):
    """Persisted role composition cannot be evaluated completely."""


class MissingRoleError(RoleGraphError):
    """A composition references a role absent from the snapshot."""


class RoleCycleError(RoleGraphError):
    """Role composition contains a cycle."""


class RoleDepthError(RoleGraphError):
    """Role composition exceeds the supported depth."""


class RoleGraph:
    """Validate a role snapshot and expand each shared subtree once.

    Exclusions subtract from this role's contribution, including inherited patterns.
    They never deny a grant contributed by an independent role. Expansions belong
    to this snapshot only; a new permission epoch builds a new graph.
    """

    def __init__(
        self, roles: Mapping[str, RoleSpec], *, catalogue: Catalogue = CATALOGUE, max_depth: int = MAX_ROLE_DEPTH
    ) -> None:
        self._roles = roles
        self._catalogue = catalogue
        self._max_depth = max_depth
        self._expanded: dict[str, RoleExpansion] = {}
        self._heights: dict[str, int] = {}
        for key in roles:
            self._visit(key, ())

    def expand(self, key: str) -> RoleExpansion:
        return self._visit(key, ())

    def _visit(self, key: str, path: tuple[str, ...]) -> RoleExpansion:
        if key in path:
            message = f"Role composition cycle: {' -> '.join((*path, key))}"
            raise RoleCycleError(message)
        if len(path) + self._heights.get(key, 1) > self._max_depth:
            message = f"Role composition exceeds depth {self._max_depth}: {' -> '.join((*path, key))}"
            raise RoleDepthError(message)
        if key in self._expanded:
            return self._expanded[key]
        if key not in self._roles:
            message = f"Missing permission role {key!r} referenced by {path!r}"
            raise MissingRoleError(message)
        role = self._roles[key]
        includes = set(role.includes)
        excluded = {node.name for pattern in role.excludes for node in self._catalogue.expand(pattern)}
        height = 1
        for child_key in role.includes_roles:
            child = self._visit(child_key, (*path, key))
            includes.update(child.includes)
            excluded.update(child.excluded)
            height = max(height, 1 + self._heights[child_key])
        result = RoleExpansion(frozenset(includes), frozenset(excluded))
        self._heights[key] = height
        self._expanded[key] = result
        return result

    def leaves(self, key: str) -> tuple[str, ...]:
        """The node names this role grants after inheritance and exclusions."""
        expansion = self.expand(key)
        nodes = {node.name for pattern in expansion.includes for node in self._catalogue.expand(pattern)}
        return tuple(sorted(nodes - expansion.excluded))


def rules_from_role(
    expansion: RoleExpansion,
    *,
    subject_kind: SubjectKind,
    origin: Origin = Origin.ROLE,
    scope_guild_id: int | None = None,
    expires_at: Instant | None = None,
    source: str = "",
    via: str | None = None,
    role_id: int | None = None,
    discord_role_id: int | None = None,
) -> tuple[Rule, ...]:
    """Turn a role expansion into the allow rules it contributes."""
    return tuple(
        Rule(
            pattern=pattern,
            effect=Effect.ALLOW,
            subject_kind=subject_kind,
            origin=origin,
            scope_guild_id=scope_guild_id,
            expires_at=expires_at,
            excluded=expansion.excluded,
            source=source,
            via=via,
            role_id=role_id,
            discord_role_id=discord_role_id,
        )
        for pattern in sorted(expansion.includes, key=lambda pattern: pattern.raw)
    )


def _applicable(
    rule: Rule,
    node: PermissionNode,
    subject: PermissionContext | None,
    now: Instant,
) -> bool:
    if rule.expires_at is not None and rule.expires_at <= now:
        return False
    if rule.scope_guild_id is not None:
        if subject is None or rule.scope_guild_id != subject.guild_id:
            return False
        # A guild-scoped rule can never satisfy a global node. The test is on the
        # node's declared scope at evaluation time rather than on anything stored
        # with the grant, so a global node added years after a guild wildcard was
        # granted is still out of that guild's reach.
        if node.scope is NodeScope.GLOBAL:
            return False
    return rule.matches(node)


def _ordering(rule: Rule) -> tuple[object, ...]:
    """Order rules by descending rank, then by stable source and pattern values.

    Allow/deny ties already agree on the verdict; stable ordering makes their
    explanation independent of database row order.
    """
    rank = rule.rank()
    negated_rank = tuple(-component for component in rank[1:])
    negated_specificity = tuple(-component for component in rank[0])
    return (negated_specificity, *negated_rank, rule.source, rule.pattern.raw, int(rule.effect))


def _lost_on(winner: Rank, loser: Rank) -> LossReason:
    for name, won, lost in zip(RANK_COMPONENTS, winner, loser, strict=True):
        if won != lost:
            return name
    # Ranks are equal, so the stable tiebreaker in `_ordering` picked between
    # them. Deny-first is part of the rank, so equally-ranked rules always agree
    # on the verdict: this rule lost nothing that would have changed the answer,
    # and `/perm can` should say so rather than leave a blank.
    return TIE


def resolve(
    node: PermissionNode | str,
    subject: PermissionContext | None,
    rules: Sequence[Rule] = (),
    *,
    catalogue: Catalogue = CATALOGUE,
    now: Instant | None = None,
) -> Decision:
    """Resolve a known node and record the rules that determine the answer.

    Unknown node names raise `UnknownPermissionNodeError`, including for the owner.
    Owner and default decisions have no trace. A forbid decision lists only matching
    forbids; other rule decisions list all applicable candidates in precedence order.
    """
    resolved = catalogue[node] if isinstance(node, str) else node
    instant = now if now is not None else Instant.now()

    if subject is not None and subject.is_bot_owner:
        # Before the forbid check and before any rule is read, so no stored rule
        # can lock the owner out of their own bot.
        return Decision(resolved.name, allowed=True, reason=Reason.OWNER)

    candidates = [rule for rule in rules if _applicable(rule, resolved, subject, instant)]

    if not candidates:
        return Decision(
            resolved.name,
            allowed=resolved.default is Default.ALLOW,
            reason=Reason.DEFAULT,
        )

    forbidding = sorted((rule for rule in candidates if rule.effect is Effect.FORBID), key=_ordering)
    if forbidding:
        trace = tuple(TraceStep(rule, rule.rank(), decisive=index == 0) for index, rule in enumerate(forbidding))
        return Decision(resolved.name, allowed=False, reason=Reason.FORBIDDEN, trace=trace)

    ranked = [(rule.rank(), rule) for rule in sorted(candidates, key=_ordering)]
    winning_rank, winner = ranked[0]
    trace = tuple(
        TraceStep(
            rule,
            rank,
            decisive=rule is winner,
            lost_on=None if rule is winner else _lost_on(winning_rank, rank),
        )
        for rank, rule in ranked
    )
    return Decision(resolved.name, allowed=winner.effect is Effect.ALLOW, reason=Reason.RULE, trace=trace)


def resolve_many(
    nodes: Iterable[PermissionNode | str],
    subject: PermissionContext | None,
    rules: Sequence[Rule] = (),
    *,
    catalogue: Catalogue = CATALOGUE,
    now: Instant | None = None,
) -> frozenset[str]:
    """Return allowed node names, evaluating every node at the same instant."""
    instant = now if now is not None else Instant.now()
    return frozenset(
        decision.node
        for decision in (resolve(node, subject, rules, catalogue=catalogue, now=instant) for node in nodes)
        if decision.allowed
    )
