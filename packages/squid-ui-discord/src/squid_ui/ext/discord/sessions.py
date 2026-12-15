"""Manage groups of live Discord panels and decide which sessions may coexist.

A Session groups one root MessageRoot with attached child message roots, such as a
main panel and its confirmation dialog. Closing a parent closes its descendant panels.
A SessionKey groups competing sessions by screen name and user, guild, or custom scope;
admission policy decides how many may occupy that key and which may be replaced.

Membership records users who joined the session, separately from the actors attributed
to attached panels. Capacity limits members per session; quota limits sessions per user
within a membership domain. These records inform admission and replacement protection;
each message root's access policy still decides who may interact with it.
"""

import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Collection, Hashable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum, StrEnum
from functools import partial
from typing import Literal, Protocol
from uuid import uuid4

import anyio

from squid_reactivity.transactions import Transaction
from squid_ui.content.text import TextLike
from squid_ui.ext.discord._shutdown import cleanup_outside_action
from squid_ui.ext.discord.delivery import Abandoned, Delivered, MessageDestination, SendResult
from squid_ui.ext.discord.lifetime import CloseReason, Lifetime
from squid_ui.ext.discord.messages.defaults import MessageRootDefaults
from squid_ui.ext.discord.messages.root import MessageRoot

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class UserScope:
    """A session scoped to one Discord user."""

    user_id: int


@dataclass(frozen=True, slots=True)
class GuildScope:
    """A session scoped to one Discord guild."""

    guild_id: int


@dataclass(frozen=True, slots=True)
class UserGuildScope:
    """A session scoped to one user within one guild."""

    user_id: int
    guild_id: int


@dataclass(frozen=True, slots=True)
class GlobalScope:
    """A process-global session scope."""


@dataclass(frozen=True, slots=True)
class CustomScope:
    """An application-defined stable, hashable scope."""

    value: Hashable


type SessionScope = UserScope | GuildScope | UserGuildScope | GlobalScope | CustomScope


@dataclass(frozen=True, slots=True)
class SessionKey:
    """A named logical session and its hashable scope.

    Durable storage accepts only the serializable scope shapes supported by its codec;
    an arbitrary CustomScope value is not necessarily persistable.
    """

    name: str
    scope: SessionScope

    @classmethod
    def user(cls, name: str, user_id: int) -> SessionKey:
        return cls(name, UserScope(user_id))

    @classmethod
    def guild(cls, name: str, guild_id: int) -> SessionKey:
        return cls(name, GuildScope(guild_id))

    @classmethod
    def user_guild(cls, name: str, user_id: int, guild_id: int) -> SessionKey:
        return cls(name, UserGuildScope(user_id, guild_id))

    @classmethod
    def global_(cls, name: str) -> SessionKey:
        return cls(name, GlobalScope())

    @classmethod
    def custom(cls, name: str, scope: Hashable) -> SessionKey:
        return cls(name, CustomScope(scope))


class RejectionReason(Enum):
    """Why a session was not admitted, including refusals discovered after delivery."""

    COLLISION = "collision"
    PROTECTED = "protected"
    SESSION_FINISHED = "session_finished"
    ADMISSION_BUSY = "admission_busy"
    QUOTA_REACHED = "quota_reached"
    RECIPE_REQUIRED = "recipe_required"
    """A durable session was attached to without the recipe its recovery would need."""
    NOT_DURABLE = "not_durable"
    """A delivery succeeded but could not be made recoverable, so it was not kept."""


@dataclass(frozen=True, slots=True)
class SessionSnapshot:
    """Immutable facts a session policy may use during local admission.

    ``id`` and ``opened_at`` do not change over a session's lifetime. Membership fields
    are a point-in-time copy too: the registry creates a fresh snapshot for a decision after
    a membership or attachment change while retaining the same identity and opening time.
    """

    id: str
    opened_at: datetime
    key: Hashable | None
    actor_id: int | None
    durable: bool = False
    local: bool = True
    members: frozenset[int] = frozenset()
    attachment_actors: frozenset[int] = frozenset()
    capacity: int | None = None

    @property
    def participants(self) -> frozenset[int]:
        """Every user attributable to this session, however they arrived.

        Derived rather than stored so a policy reads one field: explicit members, actors
        attributed to attached message roots, and the opening actor are all reasons to treat a session as
        somebody's. A policy that wants only one of them reads that field directly.
        """
        open_context = frozenset() if self.actor_id is None else frozenset({self.actor_id})
        return self.members | self.attachment_actors | open_context

    @property
    def remaining_capacity(self) -> int | None:
        """Free member slots, or `None` when this session is unbounded."""
        return None if self.capacity is None else max(self.capacity - len(self.members), 0)

    @property
    def is_durable(self) -> bool:
        """Whether the session has durable ownership/state."""
        return self.durable

    @property
    def is_local(self) -> bool:
        """Whether this process owns the live session."""
        return self.local


@dataclass(frozen=True, slots=True)
class Opened[SessionT]:
    """A session is live and registered."""

    session: SessionT
    delivered: Delivered
    """The delivery of the mount this call opened or attached."""

    def __bool__(self) -> Literal[True]:
        return True


@dataclass(frozen=True, slots=True)
class Rejected:
    """A session request was not admitted.

    Some checks run after delivery, so a refused child or root may already have appeared
    in Discord before the manager requests its cleanup.
    """

    occupants: tuple[SessionSnapshot, ...]
    reason: RejectionReason
    notice: TextLike | None = None

    def __bool__(self) -> Literal[False]:
        return False


type OpenResult = Opened | Rejected | Abandoned
type BeforeRegistration = Callable[[Session, Delivered, tuple[SessionSnapshot, ...]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class AdmissionRequest:
    """The context a collision or protection policy uses to judge replacement."""

    key: Hashable
    newcomer: SessionSnapshot
    actor_id: int | None
    required_victims: int


@dataclass(frozen=True, slots=True)
class Replace:
    """Replace these exact occupants."""

    victims: tuple[SessionSnapshot, ...]


@dataclass(frozen=True, slots=True)
class Refuse:
    """Keep every occupant and decline the open."""

    reason: RejectionReason = RejectionReason.COLLISION
    notice: TextLike | None = None


type CollisionDecision = Replace | Refuse


class CollisionPolicy(Protocol):
    """Asynchronously select exact replacement victims from immutable snapshots."""

    async def select(self, request: AdmissionRequest, occupants: tuple[SessionSnapshot, ...]) -> CollisionDecision: ...


@dataclass(frozen=True, slots=True)
class Reject:
    """Reject any open that would exceed the key's limit."""

    notice: TextLike | None = None

    async def select(self, request: AdmissionRequest, occupants: tuple[SessionSnapshot, ...]) -> CollisionDecision:
        return Refuse(notice=self.notice)


@dataclass(frozen=True, slots=True)
class ReplaceOldest:
    """Retire the oldest occupants needed to admit the newcomer."""

    async def select(self, request: AdmissionRequest, occupants: tuple[SessionSnapshot, ...]) -> CollisionDecision:
        return Replace(occupants[: request.required_victims])


class ReplacementPolicy(Protocol):
    """Asynchronously decide whether one immutable collision victim may be retired."""

    async def permits(self, request: AdmissionRequest, victim: SessionSnapshot) -> bool: ...


@dataclass(frozen=True, slots=True)
class ProtectCrossUserAttachments:
    """Keep sessions that another participant or attachment actor is using."""

    async def permits(self, request: AdmissionRequest, victim: SessionSnapshot) -> bool:
        actor_id = request.actor_id
        others = victim.participants if actor_id is None else victim.participants - {actor_id}
        allowed = not others
        # A temporary open must not silently retire a durable session. Hosts that
        # intentionally perform that operation can supply ``Unprotected`` or their own
        # protection policy.
        return allowed and (request.newcomer.durable or not victim.durable)


@dataclass(frozen=True, slots=True)
class Unprotected:
    """Allow every collision-selected replacement."""

    async def permits(self, request: AdmissionRequest, victim: SessionSnapshot) -> bool:
        return True


@dataclass(frozen=True, slots=True)
class AdmissionSpec:
    """Decide how a new session competes with existing sessions under the same key.

    The limit caps simultaneous sessions. When an open would exceed it, collision
    selects the exact sessions to retire, then replacement checks each selection.
    Defaults keep one session and replace the oldest only when no other participant
    is using it and a temporary newcomer would not displace a durable session.
    """

    limit: int | None = 1
    collision: CollisionPolicy = field(default_factory=ReplaceOldest)
    replacement: ReplacementPolicy = field(default_factory=ProtectCrossUserAttachments)

    def __post_init__(self) -> None:
        if self.limit is not None and self.limit <= 0:
            message = "session limit must be positive or None"
            raise ValueError(message)

    async def decide(self, newcomer: SessionSnapshot, occupants: tuple[SessionSnapshot, ...]) -> CollisionDecision:
        """Choose replacements from the key's occupants, supplied oldest first."""
        if newcomer.key is None or self.limit is None or len(occupants) < self.limit:
            return Replace(())
        required = len(occupants) + 1 - self.limit
        request = AdmissionRequest(newcomer.key, newcomer, newcomer.actor_id, required)
        decision = await self.collision.select(request, occupants)
        if isinstance(decision, Refuse):
            return decision

        # A policy selects identities. Check protection against current registry facts
        # even if the policy returned an older snapshot for the same identity.
        by_id = {occupant.id: occupant for occupant in occupants}
        ids = tuple(victim.id for victim in decision.victims)
        if len(ids) != required or len(set(ids)) != required or any(key not in by_id for key in ids):
            message = "collision policy must select the exact required occupants"
            raise ValueError(message)
        victims = tuple(by_id[key] for key in ids)
        for victim in victims:
            if not await self.replacement.permits(request, victim):
                return Refuse(RejectionReason.PROTECTED)
        return Replace(victims)


DEFAULT_ADMISSION = AdmissionSpec()


class MembershipStatus(StrEnum):
    """The outcome of one membership operation."""

    JOINED = "joined"
    ALREADY_MEMBER = "already_member"
    LEFT = "left"
    NOT_MEMBER = "not_member"
    AT_CAPACITY = "at_capacity"
    QUOTA_REACHED = "quota_reached"
    REFUSED = "refused"
    CONFLICT = "conflict"
    SESSION_FINISHED = "session_finished"


@dataclass(frozen=True, slots=True)
class MembershipResult:
    """What one `join` or `leave` decided, with the set it decided against."""

    user_id: int
    status: MembershipStatus
    members: frozenset[int]
    remaining_capacity: int | None

    @property
    def committed(self) -> bool:
        """Whether this operation changed the membership set."""
        return self.status in (MembershipStatus.JOINED, MembershipStatus.LEFT)


@dataclass(frozen=True, slots=True)
class _MemberScope:
    """The lock identity one user's membership operations serialize on."""

    user_id: int


def _require_user_id(user_id: int) -> int:
    """Reject the two shapes a Discord id is never allowed to take."""
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        message = "session user ids must be positive integers"
        raise ValueError(message)
    return user_id


class Session:
    """One root mount and every child mount in its operational lifetime."""

    def __init__(
        self,
        manager: SessionManager,
        root: MessageRoot,
        *,
        key: Hashable | None,
        actor_id: int | None,
        durable: bool = False,
        local: bool = True,
        snapshot: SessionSnapshot | None = None,
        members: frozenset[int] | None = None,
        capacity: int | None = None,
        quota: int | None = None,
        domain: str | None = None,
    ) -> None:
        if capacity is not None and capacity <= 0:
            message = "session capacity must be positive or None"
            raise ValueError(message)
        if quota is not None and quota <= 0:
            message = "session quota must be positive or None"
            raise ValueError(message)
        domain = domain or (key.name if isinstance(key, SessionKey) else None)
        if quota is not None and domain is None:
            message = "a session quota needs a membership domain; pass domain= or key a SessionKey"
            raise ValueError(message)
        self.key = key
        self.root = root
        self._manager = manager
        self._attachments: dict[MessageRoot, int | None] = {root: actor_id}
        # The opener is the initial member: a semantic default that makes their presence
        # explicit, not an authorization decision. Recovery supplies the stored set instead.
        if members is None:
            members = frozenset() if actor_id is None else frozenset({_require_user_id(actor_id)})
        self._members = members
        self._capacity = capacity
        self._quota = quota
        self._domain = domain
        self._snapshot = snapshot or SessionSnapshot(
            id=str(uuid4()),
            opened_at=datetime.now(UTC),
            key=key,
            actor_id=actor_id,
            durable=durable,
            local=local,
        )
        self._lifecycle_lock = asyncio.Lock()

    @property
    def message_roots(self) -> tuple[MessageRoot, ...]:
        """The root followed by attached message roots in registration order."""
        return tuple(self._attachments)

    @property
    def members(self) -> frozenset[int]:
        """The users explicitly admitted to this session."""
        return self._members

    @property
    def participants(self) -> frozenset[int]:
        """Every user attributable to this session; see `SessionSnapshot.participants`."""
        return self.snapshot.participants

    @property
    def capacity(self) -> int | None:
        """The most members this session admits, or `None` when unbounded."""
        return self._capacity

    @property
    def remaining_capacity(self) -> int | None:
        """Free member slots, or `None` when this session is unbounded."""
        return None if self._capacity is None else max(self._capacity - len(self._members), 0)

    @property
    def quota(self) -> int | None:
        """The most sessions in this domain one member may hold, or `None` for no limit."""
        return self._quota

    @property
    def domain(self) -> str | None:
        """The membership family this session belongs to; `key.name` unless overridden."""
        return self._domain

    def has_member(self, user_id: int) -> bool:
        """Whether `user_id` is an explicit member of this session."""
        return user_id in self._members

    @property
    def attachment_actors(self) -> frozenset[int]:
        """Actors attributed to non-root message roots, for replacement protection."""
        return frozenset(
            actor
            for message_root, actor in self._attachments.items()
            if message_root is not self.root and actor is not None
        )

    def parent_of(self, message_root: MessageRoot) -> MessageRoot | None:
        """Return the mount's parent, or `None` for the root or an unknown mount."""
        if message_root not in self._attachments or message_root is self.root:
            return None
        parent = message_root._lifetime.parent
        return None if parent is None else parent.root

    def actor_for(self, message_root: MessageRoot) -> int | None:
        """Return the actor attributed to one mount in this session."""
        return self._attachments.get(message_root)

    @property
    def snapshot(self) -> SessionSnapshot:
        """Return immutable current facts for admission and inspection."""
        return SessionSnapshot(
            id=self._snapshot.id,
            opened_at=self._snapshot.opened_at,
            key=self.key,
            actor_id=self._snapshot.actor_id,
            durable=self._snapshot.durable,
            local=self._snapshot.local,
            members=self._members,
            attachment_actors=self.attachment_actors,
            capacity=self._capacity,
        )

    @property
    def id(self) -> str:
        """Stable identity assigned when this session opened."""
        return self._snapshot.id

    @property
    def opened_at(self) -> datetime:
        """UTC timestamp at which this session opened."""
        return self._snapshot.opened_at

    @property
    def durable(self) -> bool:
        """Whether this session is backed by durable state."""
        return self._snapshot.durable

    @property
    def local(self) -> bool:
        """Whether this process owns the live session."""
        return self._snapshot.local

    async def attach(
        self,
        message_root: MessageRoot,
        message_destination: MessageDestination,
        *,
        actor_id: int | None = None,
        parent: MessageRoot | None = None,
    ) -> OpenResult:
        """Deliver and attach a child mount to this session."""
        parent = self.root if parent is None else parent
        async with self._deliver_attachment(
            message_root, message_destination, parent=parent, actor_id=actor_id
        ) as result:
            if not isinstance(result, Delivered):
                return result
            self._attach_existing(message_root, parent=parent, actor_id=actor_id)
            return Opened(self, result)

    def _accepts_attachment(self, parent: MessageRoot) -> bool:
        return self in self._manager._sessions and parent in self._attachments and not parent._lifetime.closed

    @asynccontextmanager
    async def _deliver_attachment(
        self,
        message_root: MessageRoot,
        message_destination: MessageDestination,
        *,
        parent: MessageRoot,
        actor_id: int | None,
    ) -> AsyncGenerator[Delivered | Abandoned | Rejected]:
        """Own delivery until registration, handing rejected or interrupted children to cleanup.

        The lock serializes attachments and membership changes, but closure can invalidate
        the parent during any await. Callers that await again must recheck before registering.
        """
        if actor_id is not None:
            _require_user_id(actor_id)
        async with self._lifecycle_lock:
            if not self._accepts_attachment(parent):
                yield Rejected((self.snapshot,), RejectionReason.SESSION_FINISHED)
                return
            async with self._deliver(message_root, message_destination, parent=parent) as result:
                if isinstance(result, Delivered) and (
                    message_root._lifetime.closed or not self._accepts_attachment(parent)
                ):
                    yield Rejected((self.snapshot,), RejectionReason.SESSION_FINISHED)
                else:
                    yield result

    def _claim(self, *roots: MessageRoot) -> None:
        """Reserve mounts across managers, including while their first delivery awaits."""
        if len(set(roots)) != len(roots) or any(root._lifetime.session is not None for root in roots):
            message = "message root already belongs to a session"
            raise ValueError(message)
        host = self.root.config.execution_host
        if host is None:
            message = "session delivery requires a running UIExecutionHost"
            raise RuntimeError(message)
        configured = self._manager.defaults.execution_host
        if (configured is not None and configured is not host) or any(
            root.config.execution_host is not host for root in roots
        ):
            message = "message root belongs to a different execution host"
            raise ValueError(message)
        host._require_running()
        for root in roots:
            root._lifetime.check_manager(self._manager)
            scope = root._lifetime.scope_owner()
            if scope is not None and scope.runtime.sessions is not self._manager:
                message = "message root belongs to a different application scope"
                raise ValueError(message)
        for root in roots:
            root._lifetime.session = self

    @asynccontextmanager
    async def _deliver(
        self, root: MessageRoot, destination: MessageDestination, *, parent: MessageRoot | None = None
    ) -> AsyncGenerator[SendResult]:
        """Expose session facts during the first render and own delivery until registration."""
        manager = self._manager
        if manager._lifetime.closed:
            message = "cannot deliver into a closed session manager"
            raise RuntimeError(message)
        if root._lifetime.closed:
            yield Abandoned()
            return
        self._claim(root)
        previous = root._lifetime.parent
        generation = root.generation
        try:
            # A scope may already own the child. Its parent must still join
            # the first delivery before running its own shutdown callbacks.
            if parent is not None:
                parent._lifetime.adopt(root._lifetime)
            elif previous is None:
                manager._lifetime.adopt(root._lifetime)
            yield await root.send(destination)
        finally:
            registered = self in manager._sessions if root is self.root else root in self._attachments
            if not registered:
                try:
                    if root.generation != generation and not root.finished:
                        # Cancellation and action rollback must not strand a delivered panel.
                        with anyio.CancelScope(shield=True):
                            await cleanup_outside_action(partial(root.finish, wait=False), root.config.execution_host)
                    elif root._lifetime.parent is not previous and not root._lifetime.closed:
                        # Restore the original scope so the caller can retry an unsent mount.
                        root._lifetime.detach()
                        if previous is not None:
                            previous.adopt(root._lifetime)
                finally:
                    root._lifetime.session = None

    async def join(
        self,
        user_id: int,
        *,
        when: Callable[[frozenset[int]], bool] | None = None,
        expect: frozenset[int] | None = None,
    ) -> MembershipResult:
        """Admit `user_id` to this session under its capacity.

        Membership is caller-authorized: the framework decides capacity and atomicity, never
        whether a user was invited, banned, paid, or assigned to a team. Perform that check
        before calling.

        `when` is an extra rule over the current members, evaluated under the session
        lifecycle lock. **It must be synchronous and pure** — that lock also serialises
        attachments and membership changes. Closure can proceed without it. A rule that is both
        asynchronous and set-dependent belongs outside the lock instead: read `members`, make
        the async decision, then commit with `expect=` and retry on `CONFLICT`.
        """
        _require_user_id(user_id)
        # Outside the lifecycle lock and before it, because a quota spans sessions: this one
        # cannot answer for the others. Every path that admits a member takes it first, so
        # one user's concurrent joins serialize while unrelated users never contend.
        async with self._manager._member_lock(user_id), self._lifecycle_lock:
            if (dead := self._membership_refusal(user_id, expect)) is not None:
                return dead
            if user_id in self._members:
                return self._membership(user_id, MembershipStatus.ALREADY_MEMBER)
            if (remaining := self.remaining_capacity) is not None and remaining <= 0:
                return self._membership(user_id, MembershipStatus.AT_CAPACITY)
            if self._quota_reached(user_id):
                return self._membership(user_id, MembershipStatus.QUOTA_REACHED)
            if when is not None and not when(self._members):
                return self._membership(user_id, MembershipStatus.REFUSED)
            self._members = self._members | {user_id}
            return self._membership(user_id, MembershipStatus.JOINED)

    async def leave(self, user_id: int, *, expect: frozenset[int] | None = None) -> MembershipResult:
        """Remove `user_id` from this session.

        The opener and the final member may both leave. An empty session stays alive; only
        the application knows when a lobby or game is over.
        """
        _require_user_id(user_id)
        async with self._lifecycle_lock:
            if (dead := self._membership_refusal(user_id, expect)) is not None:
                return dead
            if user_id not in self._members:
                return self._membership(user_id, MembershipStatus.NOT_MEMBER)
            self._members = self._members - {user_id}
            return self._membership(user_id, MembershipStatus.LEFT)

    def _membership_refusal(self, user_id: int, expect: frozenset[int] | None) -> MembershipResult | None:
        """The two refusals both operations share, checked under the lifecycle lock."""
        if self not in self._manager._sessions or self.root._lifetime.closed:
            return self._membership(user_id, MembershipStatus.SESSION_FINISHED)
        if expect is not None and expect != self._members:
            return self._membership(user_id, MembershipStatus.CONFLICT)
        return None

    def _quota_reached(self, user_id: int, *, excluding: Collection[Session] = ()) -> bool:
        """Whether admitting `user_id` here would exceed this domain's per-user quota.

        Counted by scanning the registry's live sessions rather than from a maintained index:
        a scan cannot go stale when a session finishes, loses its claim, or is recovered, and
        the population is small. `user_id` is never a member of this session yet, so this one
        is not among those counted, and neither is anything in `excluding`.
        """
        if self._quota is None:
            return False
        held = self._manager.sessions_for_member(user_id, domain=self._domain, excluding=excluding)
        return len(held) >= self._quota

    def _membership(self, user_id: int, status: MembershipStatus) -> MembershipResult:
        return MembershipResult(user_id, status, self._members, self.remaining_capacity)

    async def finish(
        self, *, disable: bool = True, wait: bool = True, reason: CloseReason = CloseReason.CLOSED
    ) -> None:
        """Close the session and its panels, optionally awaiting cleanup and callbacks.

        Closing removes the session from admission bookkeeping. Its root supervises
        child-before-parent cleanup; repeated callers observe that same shutdown.
        """
        # A failed first delivery can be retried on the same root under a new session.
        if self in self._manager._sessions or self.root.finished:
            await self.root.finish(disable=disable, wait=wait, reason=reason)

    async def wait(self) -> None:
        """Observe session shutdown without initiating it or owning its execution."""
        if self in self._manager._sessions or self.root.finished:
            await self.root.wait()

    def _attach_existing(self, message_root: MessageRoot, *, parent: MessageRoot, actor_id: int | None) -> None:
        """Register a delivered or recovered child and own it until shutdown completes."""
        if not self._accepts_attachment(parent):
            message = "attachment parent is not active in the session"
            raise ValueError(message)
        parent._lifetime.adopt(message_root._lifetime)
        self._attachments[message_root] = actor_id
        message_root._on_finishing(self._message_root_finishing)

    def _message_root_finishing(self, message_root: MessageRoot) -> None:
        # Descendants stay claimed until they each accept shutdown.
        message_root._lifetime.session = None
        if message_root not in self._attachments:
            return
        if message_root is self.root:
            self._manager._forget(self)
        else:
            for root in (message_root, *message_root._lifetime.roots()):
                self._attachments.pop(root, None)


class SessionManager:
    """The live logical sessions owned by this process."""

    def __init__(self, defaults: MessageRootDefaults = MessageRootDefaults()) -> None:  # noqa: B008  # frozen value
        self._defaults = defaults
        self._lifetime = Lifetime()
        self._by_key: dict[Hashable, list[Session]] = {}
        self._sessions: dict[Session, None] = {}
        self._locks: dict[Hashable, asyncio.Lock] = {}
        self._waiting: dict[Hashable, int] = {}

    @property
    def defaults(self) -> MessageRootDefaults:
        """The installed runtime owns the execution host for its entire lifetime."""
        return self._defaults

    @defaults.setter
    def defaults(self, defaults: MessageRootDefaults) -> None:
        if self._lifetime.parent is not None and defaults.execution_host is not self._defaults.execution_host:
            message = "cannot replace an installed Discord runtime's execution host"
            raise ValueError(message)
        self._defaults = defaults

    async def open(
        self,
        message_root: MessageRoot,
        message_destination: MessageDestination,
        *,
        transaction: Transaction | None = None,
        key: Hashable | None = None,
        admission: AdmissionSpec = DEFAULT_ADMISSION,
        actor_id: int | None = None,
        durable: bool = False,
        local: bool = True,
        snapshot: SessionSnapshot | None = None,
        capacity: int | None = None,
        quota: int | None = None,
        domain: str | None = None,
    ) -> OpenResult:
        """Admit, deliver, and register one new root session.

        ``durable`` and ``local`` are descriptive admission facts.  A caller restoring a
        session may pass its immutable ``snapshot`` instead to retain the original identity
        and opening time.  ``capacity`` caps the session's explicit members; it is a fact of
        this session rather than of the key contest, so it is not part of ``admission``.

        Once registered, the newcomer is admitted. Every selected incumbent is retired;
        Pass the handler transaction to defer retirement until it commits. Otherwise,
        retirement completes before this call returns. Cleanup failures are logged and
        remain available through the incumbent's ``wait()``, without
        changing the successful admission result.
        """
        if not isinstance(message_root, MessageRoot):
            message = "Expected a MessageRoot. Use MessageRootDefaults.mount to create one."
            raise TypeError(message)

        async with self._admission(key) as retiring:
            return await self._open_locked(
                message_root,
                message_destination,
                retiring=retiring,
                key=key,
                admission=admission,
                actor_id=actor_id,
                durable=durable,
                local=local,
                snapshot=snapshot,
                capacity=capacity,
                quota=quota,
                domain=domain,
                remote_occupants=(),
                before_registration=None,
                session_type=Session,
                transaction=transaction,
            )

    async def _open_coordinated[SessionT: Session](
        self,
        message_root: MessageRoot,
        message_destination: MessageDestination,
        *,
        transaction: Transaction | None = None,
        key: SessionKey,
        admission: AdmissionSpec,
        actor_id: int | None,
        snapshot: SessionSnapshot,
        remote_occupants: tuple[SessionSnapshot, ...],
        before_registration: BeforeRegistration,
        session_type: type[SessionT],
        capacity: int | None = None,
        quota: int | None = None,
        domain: str | None = None,
    ) -> Opened[SessionT] | Rejected | Abandoned:
        """Open under the registry lock with a caller-owned external commit boundary.

        Durability uses this to keep the incumbent until promotion and fenced persistence
        both succeed. It is deliberately package-private: ordinary hosts should call `open`.
        """
        async with self._admission(key) as retiring:
            return await self._open_locked(
                message_root,
                message_destination,
                retiring=retiring,
                key=key,
                admission=admission,
                actor_id=actor_id,
                durable=True,
                local=True,
                snapshot=snapshot,
                capacity=capacity,
                quota=quota,
                domain=domain,
                remote_occupants=remote_occupants,
                before_registration=before_registration,
                session_type=session_type,
                transaction=transaction,
            )

    def _register_recovered[SessionT: Session](
        self,
        root: MessageRoot,
        *,
        key: SessionKey,
        actor_id: int | None,
        snapshot: SessionSnapshot,
        attachments: tuple[tuple[MessageRoot, MessageRoot, int | None], ...],
        session_type: type[SessionT],
        members: frozenset[int] | None = None,
        capacity: int | None = None,
        quota: int | None = None,
        domain: str | None = None,
    ) -> SessionT:
        """Register a frontend-reconnected session without delivering its message roots again."""
        session = session_type(
            self,
            root,
            key=key,
            actor_id=actor_id,
            durable=True,
            local=True,
            snapshot=snapshot,
            members=members,
            capacity=capacity,
            quota=quota,
            domain=domain,
        )
        session._claim(root, *(child for child, _, _ in attachments))
        self._register(session)
        for message_root, parent, message_root_actor_id in attachments:
            session._attach_existing(message_root, parent=parent, actor_id=message_root_actor_id)
        return session

    def get(self, key: Hashable) -> tuple[Session, ...]:
        """Return the sessions occupying ``key`` in registration order."""
        return tuple(self._by_key.get(key, ()))

    def session_for(self, message_root: MessageRoot) -> Session | None:
        """Return the owning session, including read-only access during initial delivery.

        The first render can inspect admission facts. Attaching panels or changing
        membership requires a registered session.
        """
        session = message_root._lifetime.session
        if session is None or session._manager is not self or session.root.finished:
            return None
        return session

    def sessions_for_member(
        self, user_id: int, *, domain: str | None = None, excluding: Collection[Session] = ()
    ) -> tuple[Session, ...]:
        """Return this user's explicit memberships in registration order.

        ``domain`` restricts the membership family. ``excluding`` omits sessions being retired
        during a replacement, so quota checks do not count both the old and new seats.
        """
        retiring = {session.id for session in excluding}
        return tuple(
            session
            for session in self._sessions
            if user_id in session.members
            and (domain is None or session.domain == domain)
            and session.id not in retiring
        )

    def _member_lock(self, user_id: int) -> AbstractAsyncContextManager[None]:
        """Serialize one user's admissions across every session in this registry."""
        return self._lock_for(_MemberScope(user_id))

    def find(self, session_id: str) -> Session | None:
        """Return a live session by its stable diagnostic identity."""
        return next((session for session in self._sessions if session.id == session_id), None)

    async def close(self, key: Hashable, *, disable: bool = True) -> None:
        """End sessions active under key now. Use session.wait() for a prior closure."""
        await Lifetime.finish_roots(
            tuple(session.root for session in self.get(key)), disable=disable, reason=CloseReason.CLOSED
        )

    async def close_all(self, *, disable: bool = True, reason: CloseReason = CloseReason.CLOSED) -> None:
        """Close the current active sessions and await their results. Already closing sessions are unregistered."""
        await Lifetime.finish_roots(tuple(session.root for session in self._sessions), disable=disable, reason=reason)

    def active(self) -> Iterator[Session]:
        """Yield every live session in registration order."""
        yield from tuple(self._sessions)

    @asynccontextmanager
    async def _admission(self, key: Hashable | None) -> AsyncGenerator[list[Session]]:
        """Remove incumbents under the admission lock, then join their shutdown outside it."""
        retiring: list[Session] = []
        async with self._lock_for(key) if key is not None else nullcontext():
            yield retiring
            if not retiring:
                return
            # Transfer all retirements before cancellation can interrupt the opener.
            with anyio.CancelScope(shield=True):
                for session in retiring:
                    if session.root.finished:
                        continue
                    try:
                        await session.finish(wait=False, reason=CloseReason.REPLACED)
                    except Exception:
                        logger.exception("failed to retire replaced session %s", session.id)

        # A finish callback can itself open a panel under the same key.
        for session in retiring:
            if session.root.finished:
                try:
                    await session.wait()
                except Exception:
                    logger.exception("cleanup failed for replaced session %s", session.id)

    async def _open_locked(
        self,
        message_root: MessageRoot,
        message_destination: MessageDestination,
        *,
        retiring: list[Session],
        transaction: Transaction | None = None,
        key: Hashable | None,
        admission: AdmissionSpec,
        actor_id: int | None,
        durable: bool,
        local: bool,
        snapshot: SessionSnapshot | None,
        capacity: int | None,
        quota: int | None,
        domain: str | None,
        remote_occupants: tuple[SessionSnapshot, ...],
        before_registration: BeforeRegistration | None,
        session_type: type[Session],
    ) -> OpenResult:
        occupants = () if key is None else self._live_occupants(key)
        local_summaries = tuple(session.snapshot for session in occupants)
        local_by_id = {session.id: session for session in occupants}
        snapshots = (*local_summaries, *(snapshot for snapshot in remote_occupants if snapshot.id not in local_by_id))
        snapshots = tuple(sorted(snapshots, key=lambda occupant: (occupant.opened_at, occupant.id)))
        newcomer = session_type(
            self,
            message_root,
            key=key,
            actor_id=actor_id,
            durable=durable,
            local=local,
            snapshot=snapshot,
            capacity=capacity,
            quota=quota,
            domain=domain,
        )
        decision = await admission.decide(newcomer.snapshot, snapshots)
        if isinstance(decision, Refuse):
            return Rejected(snapshots, decision.reason, decision.notice)
        # Remote victims participate in durable registration but have no local root to retire.
        victims = tuple(local_by_id[victim.id] for victim in decision.victims if victim.id in local_by_id)

        # Advisory: the authoritative check is under the member lock below, but refusing
        # here means a doomed open costs no Discord message. Counted against the membership
        # this open will leave behind, because the victims below are still registered and a
        # caller replacing their own session would otherwise be counted in two seats at once.
        if actor_id is not None and newcomer._quota_reached(actor_id, excluding=victims):
            return Rejected(snapshots, RejectionReason.QUOTA_REACHED)

        async with newcomer._deliver(message_root, message_destination) as result:
            if isinstance(result, Abandoned):
                return result

            # Hold the same lock as join() from the authoritative quota check through
            # external persistence and registration to avoid granting the last seat twice.
            async with self._member_lock(actor_id) if actor_id is not None else nullcontext():
                if message_root._lifetime.closed or self._lifetime.closed:
                    return Rejected(snapshots, RejectionReason.SESSION_FINISHED)
                if actor_id is not None and newcomer._quota_reached(actor_id, excluding=victims):
                    return Rejected(snapshots, RejectionReason.QUOTA_REACHED)
                if before_registration is not None:
                    await before_registration(newcomer, result, decision.victims)
                    if message_root._lifetime.closed or self._lifetime.closed:
                        return Rejected(snapshots, RejectionReason.SESSION_FINISHED)
                self._register(newcomer)

        host = message_root.config.execution_host
        if not victims:
            return Opened(newcomer, result)
        if transaction is not None and host is not None:
            # A panel cannot close inside an action's transaction, so an open from a button
            # press retires the sessions it replaces once that action commits. If the action
            # rolls back, the opener discards the newcomer and the replaced sessions stay open.
            transaction.after_commit(lambda _commit: host.start_cleanup(partial(self._retire, victims, newcomer)))
        else:
            retiring.extend(victims)
        return Opened(newcomer, result)

    async def _retire(self, victims: tuple[Session, ...], newcomer: Session) -> None:
        """Close sessions replaced by newcomer, logging failures instead of raising them."""
        try:
            await Lifetime.finish_roots(tuple(session.root for session in victims), reason=CloseReason.REPLACED)
        except Exception:
            # Admission has committed. Retired-session failures remain observable through
            # their shutdown results, but must not turn a successful open into a retry.
            logger.exception("replacement cleanup failed after admitting session %s", newcomer.id)

    def _live_occupants(self, key: Hashable) -> tuple[Session, ...]:
        occupants = self._by_key.get(key, [])
        for session in tuple(occupants):
            if session.root.finished:
                logger.warning("session %s held a finished root; discarding it", key)
                self._forget(session)
        return tuple(self._by_key.get(key, ()))

    def _register(self, session: Session) -> None:
        root = session.root
        if root._lifetime.parent is None:
            self._lifetime.adopt(root._lifetime)
        root._on_finishing(session._message_root_finishing)
        self._sessions[session] = None
        if session.key is not None:
            self._by_key.setdefault(session.key, []).append(session)

    def _forget(self, session: Session) -> None:
        self._sessions.pop(session, None)
        if session.key is not None:
            occupants = self._by_key.get(session.key)
            if occupants is not None and session in occupants:
                occupants.remove(session)
                if not occupants:
                    del self._by_key[session.key]

    @asynccontextmanager
    async def _lock_for(self, key: Hashable) -> AsyncGenerator[None]:
        """Serialize opens on one key, keeping no idle lock objects."""
        lock = self._locks.get(key)
        if lock is None:
            lock = self._locks[key] = asyncio.Lock()
        self._waiting[key] = self._waiting.get(key, 0) + 1
        try:
            async with lock:
                yield
        finally:
            remaining = self._waiting[key] - 1
            if remaining:
                self._waiting[key] = remaining
            else:
                del self._waiting[key]
                del self._locks[key]
