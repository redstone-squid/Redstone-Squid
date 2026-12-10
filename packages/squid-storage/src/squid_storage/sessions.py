"""Durable session records protected by expiring claims and scope reservations."""

import math
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class SessionRecord:
    """One published session, keyed globally and grouped by scope.

    The store preserves both payload strings without interpreting or validating them.
    """

    key: str
    scope: str
    snapshot_payload: str
    record_payload: str


@dataclass(frozen=True, slots=True)
class ClaimToken:
    """Opaque proof of one record claim.

    Stores mint a strictly newer fence for every successful claim or admission
    commit. Callers must carry the token unchanged and must not interpret its
    private fence value.
    """

    key: str
    owner: str
    _fence: int = field(repr=False)


@dataclass(frozen=True, slots=True)
class AdmissionToken:
    """Opaque proof of a short-lived exclusive reservation on one scope."""

    scope: str
    owner: str
    _fence: int = field(repr=False)


@runtime_checkable
class DurableSessionStore(Protocol):
    """Store sessions under expiring claims and admit replacements atomically.

    A claim lets one host update an existing session for a limited time. To open
    a session, reserve its scope, inspect the existing records, choose which ones
    to retire, and commit the newcomer. This admission reservation lets competing
    hosts coordinate replacement decisions for the same scope. The returned claim
    then authorizes saving the new session; renew it to keep that authority.

    Reads do not require a claim, and lease expiry leaves published records intact.
    Renewal, saving, and deletion require an unexpired claim with the current fence.
    Release and abandon also accept expired tokens if no newer token superseded them.
    Reclaiming or reserving as the same owner still invalidates the previous token.

    Inspect returns None for a lost reservation and an empty tuple for a valid empty
    scope. Commit consumes a valid reservation, retires the named victims, and publishes
    one claimed newcomer atomically. Existing victims must belong to that scope; absent
    victims are harmless. An existing destination key must be named as a victim.
    A lost reservation or conflicting record makes commit return None without consuming
    the reservation. Invalid arguments raise validation errors.

    Keys, owners, and scopes must be nonempty; leases must be finite and positive.
    """

    async def list(self) -> tuple[SessionRecord, ...]: ...

    async def load(self, key: str) -> SessionRecord | None: ...

    async def claim(self, key: str, owner: str, lease_seconds: float) -> ClaimToken | None: ...

    async def renew(self, token: ClaimToken, lease_seconds: float) -> bool: ...

    async def save(self, token: ClaimToken, snapshot_payload: str, record_payload: str) -> bool: ...

    async def delete(self, token: ClaimToken) -> bool: ...

    async def release(self, token: ClaimToken) -> bool: ...

    async def reserve(self, scope: str, owner: str, lease_seconds: float) -> AdmissionToken | None: ...

    async def inspect(self, reservation: AdmissionToken) -> tuple[SessionRecord, ...] | None: ...

    async def commit(
        self,
        reservation: AdmissionToken,
        *,
        key: str,
        snapshot_payload: str,
        record_payload: str,
        victims: tuple[str, ...],
        lease_seconds: float,
    ) -> ClaimToken | None: ...

    async def abandon(self, reservation: AdmissionToken) -> bool: ...


def _validate_key(key: str) -> None:
    if not key:
        message = "durable session key must not be empty"
        raise ValueError(message)


def _validate_scope(scope: str) -> None:
    if not scope:
        message = "durable session scope must not be empty"
        raise ValueError(message)


def _validate_owner(owner: str) -> None:
    if not owner:
        message = "durable session owner must not be empty"
        raise ValueError(message)


def _validate_lease_seconds(lease_seconds: float) -> None:
    if not math.isfinite(lease_seconds) or lease_seconds <= 0:
        message = "durable session lease must be a finite positive duration"
        raise ValueError(message)


def _validate_victims(victims: tuple[str, ...]) -> None:
    if len(victims) != len(set(victims)):
        message = "durable session retirement victims must be unique"
        raise ValueError(message)
    for victim in victims:
        _validate_key(victim)
