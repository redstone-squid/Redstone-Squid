"""Decide whether a press may run now.

Access policies govern the whole message. Guards govern individual actions,
such as a cooldown or a privileged button on a public panel. Guards run only
on dispatch. Use `available=` for render-time feedback.

Return `ledger.ask(Challenge(...))` to request confirmation. Approval starts
a fresh admission pass and replays the questions the actor answered.
"""

import asyncio
import math
import time
from bisect import bisect_right
from collections.abc import Awaitable, Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from inspect import isawaitable
from typing import TYPE_CHECKING, Any, Protocol, cast, overload

from squid_ui.content.text import TextLike
from squid_ui.interactions import ActionEvent

if TYPE_CHECKING:
    from squid_ui.runtime.definition import Component


@dataclass(frozen=True, slots=True)
class GuardDecision:
    """One guard's answer, and the wording a denial is entitled to."""

    allowed: bool
    reason: TextLike | None = None
    """Author wording for a denial; `None` falls back to chrome."""
    retry_after: float | None = None
    """Seconds until the same press would be admitted, when the guard can say."""


ADMIT = GuardDecision(allowed=True)
"""The shared admission verdict; guards return this rather than building one."""


def deny(reason: TextLike | None = None, *, retry_after: float | None = None) -> GuardDecision:
    """Refuse a press, optionally with wording and a delay.

    `reason` wins over `retry_after` when both are given: explicit author wording beats
    generated wording, and the delay is then advisory metadata for a host reading decisions.
    """
    return GuardDecision(False, reason, retry_after)  # noqa: FBT003


class ChallengeResolver(Protocol):
    """The two answers a presented challenge can be given, from inside its own dialog.

    Both are one-shot and neither blocks: `approve` hands the press to something that will
    run it outside the dialog's own dispatch, and returns.
    """

    async def approve(self) -> None: ...

    async def decline(self) -> None: ...


@dataclass(frozen=True, slots=True)
class Challenge:
    """Admission deferred to the actor. Approval re-enters the same press from the top.

    Return `ledger.ask(challenge)` from your guard so a matching approval
    can be consumed on replay. The frontend must supply a challenge presenter.
    """

    ask: Callable[[ChallengeResolver], Component]
    """Builds the dialog. Called once per challenge, with the resolver its controls answer through."""
    deadline: float | None = 120.0
    """Seconds the dialog stays answerable; `None` leaves it up for the mount's lifetime."""
    on_decline: TextLike | None = None
    """Private wording shown when the actor declines; `None` says nothing, because a dialog
    that closes is already the answer."""


type GuardResult = GuardDecision | Challenge
"""What one admission pass may answer: yes, no, or a question."""


class GuardScope(StrEnum):
    """Whose behaviour a stateful guard counts."""

    ACTOR = "actor"
    MOUNT = "mount"


@dataclass(frozen=True, slots=True, eq=False)
class GuardKind[ValueT]:
    """A typed bucket identity. Reuse the same instance across renders. Names are diagnostic."""

    name: str


@dataclass(frozen=True, slots=True)
class GuardKey[ValueT]:
    """A typed ledger entry combining guard kind, action key, and actor or mount scope."""

    action: str
    kind: GuardKind[ValueT]
    actor: str | None


@dataclass(slots=True)
class _Staged:
    """Buffer ledger changes for one admission pass, including read-your-writes behavior.

    A challenge discards the pass so an unanswered confirmation cannot spend
    earlier cooldowns. Ordinary denials preserve earlier guards' writes.
    """

    actor: str
    approvals: Iterator[Challenge]
    token: object = field(default_factory=object)
    writes: dict[GuardKey[Any], Any] = field(default_factory=dict)
    cleared: set[GuardKey[Any]] = field(default_factory=set)
    cleared_all: bool = False


# Nested checks may use other ledgers. Keep only tokens in inherited task
# contexts so they cannot retain completed writes or challenge callbacks.
_ADMISSIONS: ContextVar[tuple[object, ...]] = ContextVar("squid_ui_guard_admissions", default=())


@dataclass(slots=True)
class _LedgerState:
    entries: dict[GuardKey[Any], Any] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    active: _Staged | None = None


@dataclass(frozen=True, slots=True)
class GuardLedger:
    """MessageRoot-owned state for stateful guards, seen by a guard as one action-scoped view.

    Guard objects are rebuilt by the factories on every render, so they cannot hold state.
    The mount owns one ledger for its whole lifetime and hands each dispatch a view bound to
    the action key being pressed; `bucket` defaults to that key, so two actions carrying
    `cooldown(5)` get two buckets, while `cooldown(5, key="votes")` on both gets one.
    """

    action: str = ""
    now: Callable[[], float] = time.monotonic
    _state: _LedgerState = field(default_factory=_LedgerState, repr=False, compare=False)

    @property
    def _staged(self) -> _Staged | None:
        active = self._state.active
        return active if active is not None and active.token in _ADMISSIONS.get() else None

    def for_action(self, action: str) -> GuardLedger:
        """A view of this ledger scoped to one action key; the entries are shared."""
        return replace(self, action=action)

    async def check(self, guard: Guard, event: ActionEvent, *, approvals: tuple[Challenge, ...] = ()) -> GuardResult:
        """Run one admission pass, replaying only this submission's approved questions.

        All actions share the lock because explicit bucket keys can cross actions.
        Release it before the host runs the handler or presents a challenge.
        """
        state = self._state
        if self._staged is not None:
            message = "an admission pass is already open. Compose guards with guard.admit(event, ledger)"
            raise RuntimeError(message)
        async with state.lock:
            staged = _Staged(event.actor.id, iter(approvals))
            state.active = staged
            try:
                with _ADMISSIONS.set((*_ADMISSIONS.get(), staged.token)):
                    decision = await guard.admit(event, self)
            finally:
                state.active = None
            if isinstance(decision, Challenge):
                return decision
            if staged.cleared_all:
                state.entries.clear()
            for key in staged.cleared:
                state.entries.pop(key, None)
            state.entries.update(staged.writes)
            return decision

    def ask(self, challenge: Challenge) -> GuardResult:
        """Consume a matching approval in order, or ask the actor this question.

        Use a stable callable for Challenge.ask so a replay can identify the
        same question even when an earlier predicate takes a different branch.
        """
        if (staged := self._staged) is not None and any(previous == challenge for previous in staged.approvals):
            return ADMIT
        return challenge

    def bucket[ValueT](
        self,
        kind: GuardKind[ValueT],
        *,
        per: GuardScope = GuardScope.ACTOR,
        actor: str | None = None,
        key: str | None = None,
    ) -> GuardKey[ValueT]:
        """Address a guard value. Actor scope defaults to the actor being checked."""
        if per is GuardScope.MOUNT:
            actor = None
        elif actor is None:
            if (staged := self._staged) is None:
                message = "an actor-scoped bucket needs an explicit actor outside admission"
                raise ValueError(message)
            actor = staged.actor
        return GuardKey(self.action if key is None else key, kind, actor)

    # The `None` case comes first because it is the narrower one: `default: ValueT` also admits
    # `None` whenever the key's value type does, which would make this second overload dead.
    @overload
    def read[ValueT](self, key: GuardKey[ValueT], default: None) -> ValueT | None: ...

    @overload
    def read[ValueT](self, key: GuardKey[ValueT], default: ValueT) -> ValueT: ...

    def read[ValueT](self, key: GuardKey[ValueT], default: ValueT | None) -> ValueT | None:
        """Read the staged or stored value, falling back to default for missing entries or None.

        A staged clear hides the underlying entry until the admission pass commits.
        """
        if (staged := self._staged) is not None:
            if key in staged.writes:
                stored = staged.writes[key]
                return default if stored is None else cast(ValueT, stored)
            if staged.cleared_all or key in staged.cleared:
                return default
        stored = self._state.entries.get(key)
        return default if stored is None else cast(ValueT, stored)

    def write[ValueT](self, key: GuardKey[ValueT], value: ValueT) -> None:
        if (staged := self._staged) is not None:
            staged.writes[key] = value
            staged.cleared.discard(key)
            return
        self._state.entries[key] = value

    def clear(self, key: GuardKey[Any] | None = None) -> None:
        """Forget one entry, or every entry shared by this mount's ledger.

        Clearing an action-scoped view without a key still clears the whole ledger.
        """
        if (staged := self._staged) is not None:
            if key is None:
                staged.writes.clear()
                staged.cleared.clear()
                staged.cleared_all = True
                return
            staged.writes.pop(key, None)
            staged.cleared.add(key)
            return
        if key is None:
            self._state.entries.clear()
            return
        self._state.entries.pop(key, None)


class Guard(Protocol):
    """Decide whether one press may execute, given the mount's guard ledger."""

    async def admit(self, event: ActionEvent, ledger: GuardLedger) -> GuardResult: ...


_COOLDOWN = GuardKind[float]("cooldown")
"""When this actor last passed the cooldown."""


@dataclass(frozen=True, slots=True)
class _Cooldown:
    seconds: float
    per: GuardScope
    key: str | None

    async def admit(self, event: ActionEvent, ledger: GuardLedger) -> GuardDecision:
        bucket = ledger.bucket(_COOLDOWN, per=self.per, actor=event.actor.id, key=self.key)
        now = ledger.now()
        last: float | None = ledger.read(bucket, None)
        if last is not None and (remaining := last + self.seconds - now) > 0:
            return deny(retry_after=remaining)
        ledger.write(bucket, now)
        return ADMIT


@dataclass(frozen=True, slots=True)
class _When:
    predicate: Callable[[ActionEvent], bool | Awaitable[bool]]
    reason: TextLike | None

    async def admit(self, event: ActionEvent, ledger: GuardLedger) -> GuardDecision:
        del ledger
        decision = self.predicate(event)
        allowed = await decision if isawaitable(decision) else decision
        return ADMIT if allowed else deny(self.reason)


_ONCE = GuardKind[bool]("once")
"""Whether this actor has already spent their single press."""


@dataclass(frozen=True, slots=True)
class _Once:
    per: GuardScope
    key: str | None

    async def admit(self, event: ActionEvent, ledger: GuardLedger) -> GuardDecision:
        bucket = ledger.bucket(_ONCE, per=self.per, actor=event.actor.id, key=self.key)
        if ledger.read(bucket, default=False):
            return deny()
        ledger.write(bucket, value=True)
        return ADMIT


_RATE_LIMIT = GuardKind[tuple[float, tuple[float, ...]]]("rate_limit")
"""The longest window seen for this bucket and the timestamps it still needs."""


@dataclass(frozen=True, slots=True)
class _RateLimit:
    count: int
    per_seconds: float
    per: GuardScope
    key: str | None

    async def admit(self, event: ActionEvent, ledger: GuardLedger) -> GuardDecision:
        bucket = ledger.bucket(_RATE_LIMIT, per=self.per, actor=event.actor.id, key=self.key)
        now = ledger.now()
        window, presses = ledger.read(bucket, (self.per_seconds, ()))
        window = max(window, self.per_seconds)
        presses = presses[bisect_right(presses, now - window) :]
        # A more permissive guard sharing the key can admit more than our count.
        # Wait until fewer than count presses remain in our own window.
        if len(presses) >= self.count and (delay := presses[-self.count] + self.per_seconds - now) > 0:
            ledger.write(bucket, (window, presses))
            return deny(retry_after=delay)
        ledger.write(bucket, (window, (*presses, now)))
        return ADMIT


@dataclass(frozen=True, slots=True)
class _Until:
    deadline: datetime
    reason: TextLike | None

    def __post_init__(self) -> None:
        if self.deadline.tzinfo is None or self.deadline.utcoffset() is None:
            message = "deadline must be a timezone-aware datetime"
            raise ValueError(message)

    async def admit(self, event: ActionEvent, ledger: GuardLedger) -> GuardDecision:
        del event, ledger
        # Wall clock, unlike the elapsed-interval guards: a deadline is a fact about the
        # world, not about how long this process has been running.
        return ADMIT if datetime.now(UTC) < self.deadline else deny(self.reason)


@dataclass(frozen=True, slots=True)
class _AllOf:
    guards: tuple[Guard, ...]

    async def admit(self, event: ActionEvent, ledger: GuardLedger) -> GuardResult:
        for guard in self.guards:
            decision = await guard.admit(event, ledger)
            if isinstance(decision, Challenge) or not decision.allowed:
                return decision
        return ADMIT


@dataclass(frozen=True, slots=True)
class _AnyOf:
    guards: tuple[Guard, ...]

    async def admit(self, event: ActionEvent, ledger: GuardLedger) -> GuardResult:
        last = deny()
        for guard in self.guards:
            decision = await guard.admit(event, ledger)
            # A challenge needs an answer; trying later alternatives would bypass it.
            if isinstance(decision, Challenge):
                return decision
            if decision.allowed:
                return decision
            last = decision
        return last


def cooldown(seconds: float, *, per: GuardScope = GuardScope.ACTOR, key: str | None = None) -> Guard:
    """Admit at most one press every `seconds`, counted per actor unless `per` says otherwise.

    The clock starts at admission, not at commit: a handler that fails still spends the
    cooldown, so a failing action cannot become an unguarded retry loop.
    """
    if seconds <= 0 or not math.isfinite(seconds):
        message = "cooldown seconds must be positive and finite"
        raise ValueError(message)
    return _Cooldown(seconds, per, key)


def when(predicate: Callable[[ActionEvent], bool | Awaitable[bool]], *, reason: TextLike | None = None) -> Guard:
    """Admit while `predicate` holds; it may be synchronous or awaitable."""
    return _When(predicate, reason)


def once(*, per: GuardScope = GuardScope.ACTOR, key: str | None = None) -> Guard:
    """Admit one press for the life of the mount, per actor unless `per` says otherwise."""
    return _Once(per, key)


def rate_limit(
    count: int,
    per_seconds: float,
    *,
    per: GuardScope = GuardScope.ACTOR,
    key: str | None = None,
) -> Guard:
    """Admit `count` presses per rolling `per_seconds` window.

    Guards sharing a bucket retain presses for the longest window seen so far.
    Extending that window cannot recover already expired history.
    """
    if count < 1:
        message = "count must be at least 1"
        raise ValueError(message)
    if per_seconds <= 0 or not math.isfinite(per_seconds):
        message = "rate limit window must be positive and finite"
        raise ValueError(message)
    return _RateLimit(count, per_seconds, per, key)


def until(deadline: datetime, *, reason: TextLike | None = None) -> Guard:
    """Admit until an aware `deadline` passes, and never again."""
    return _Until(deadline, reason)


def all_of(*guards: Guard) -> Guard:
    """Run guards in order, stopping at the first denial or challenge; an empty chain admits.

    Earlier stateful writes survive an ordinary denial. Put permission checks before
    cooldowns when denial should not spend them. The ledger discards staged writes
    when a challenge is returned and checks admission again after approval.
    """
    return _AllOf(guards)


def any_of(*guards: Guard) -> Guard:
    """Run guards until one admits or challenges; otherwise return the last denial.

    An empty chain denies. Earlier guards' ledger changes are retained unless the
    ledger discards a challenged pass. Put unconditional alternatives before a
    confirmation guard when they should admit without prompting.
    """
    return _AnyOf(guards)


__all__ = [
    "ADMIT",
    "Challenge",
    "ChallengeResolver",
    "Guard",
    "GuardDecision",
    "GuardKey",
    "GuardKind",
    "GuardLedger",
    "GuardResult",
    "GuardScope",
    "all_of",
    "any_of",
    "cooldown",
    "deny",
    "once",
    "rate_limit",
    "until",
    "when",
]
