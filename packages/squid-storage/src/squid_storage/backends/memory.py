"""In-process session and scoped stores."""

import asyncio
import time
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from datetime import timedelta

from squid_storage.backends._sql import _decode, _StoredValue
from squid_storage.scoped import Slot, _effective_ttl
from squid_storage.sessions import (
    AdmissionToken,
    ClaimToken,
    SessionRecord,
    _validate_key,
    _validate_lease_seconds,
    _validate_owner,
    _validate_scope,
    _validate_victims,
)

_MISSING = object()


@dataclass(slots=True)
class _MemoryLease:
    owner: str
    fence: int
    expires_at: float


class MemorySessionStore:
    """Serialize the session-store contract under one in-process lock."""

    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._records: dict[str, SessionRecord] = {}
        self._claims: dict[str, _MemoryLease] = {}
        self._admissions: dict[str, _MemoryLease] = {}
        self._next_fence = 0
        self._clock = clock
        self._lock = asyncio.Lock()

    async def list(self) -> tuple[SessionRecord, ...]:
        async with self._lock:
            return tuple(self._records[key] for key in sorted(self._records))

    async def load(self, key: str) -> SessionRecord | None:
        _validate_key(key)
        async with self._lock:
            return self._records.get(key)

    async def claim(self, key: str, owner: str, lease_seconds: float) -> ClaimToken | None:
        _validate_key(key)
        _validate_owner(owner)
        _validate_lease_seconds(lease_seconds)
        async with self._lock:
            if key not in self._records:
                return None
            now = self._clock()
            current = self._claims.get(key)
            if current is not None and current.owner != owner and current.expires_at > now:
                return None
            fence = self._mint_fence()
            self._claims[key] = _MemoryLease(owner, fence, now + lease_seconds)
            return ClaimToken(key, owner, fence)

    async def renew(self, token: ClaimToken, lease_seconds: float) -> bool:
        _validate_lease_seconds(lease_seconds)
        async with self._lock:
            current = self._active_claim(token)
            if current is None:
                return False
            current.expires_at = self._clock() + lease_seconds
            return True

    async def save(self, token: ClaimToken, snapshot_payload: str, record_payload: str) -> bool:
        async with self._lock:
            if self._active_claim(token) is None:
                return False
            record = self._records.get(token.key)
            if record is None:
                return False
            self._records[token.key] = SessionRecord(token.key, record.scope, snapshot_payload, record_payload)
            return True

    async def delete(self, token: ClaimToken) -> bool:
        async with self._lock:
            if self._active_claim(token) is None:
                return False
            self._records.pop(token.key, None)
            self._claims.pop(token.key, None)
            return True

    async def release(self, token: ClaimToken) -> bool:
        async with self._lock:
            if not self._matches(self._claims.get(token.key), token.owner, token._fence):
                return False
            self._claims.pop(token.key, None)
            return True

    async def reserve(self, scope: str, owner: str, lease_seconds: float) -> AdmissionToken | None:
        _validate_scope(scope)
        _validate_owner(owner)
        _validate_lease_seconds(lease_seconds)
        async with self._lock:
            now = self._clock()
            current = self._admissions.get(scope)
            if current is not None and current.owner != owner and current.expires_at > now:
                return None
            fence = self._mint_fence()
            self._admissions[scope] = _MemoryLease(owner, fence, now + lease_seconds)
            return AdmissionToken(scope, owner, fence)

    async def inspect(self, reservation: AdmissionToken) -> tuple[SessionRecord, ...] | None:
        async with self._lock:
            if self._active_admission(reservation) is None:
                return None
            return tuple(record for record in self._ordered_records() if record.scope == reservation.scope)

    async def commit(
        self,
        reservation: AdmissionToken,
        *,
        key: str,
        snapshot_payload: str,
        record_payload: str,
        victims: tuple[str, ...],
        lease_seconds: float,
    ) -> ClaimToken | None:
        _validate_key(key)
        _validate_victims(victims)
        _validate_lease_seconds(lease_seconds)
        async with self._lock:
            if self._active_admission(reservation) is None:
                return None
            victim_keys = set(victims)
            if not self._valid_retirement(reservation.scope, key, victim_keys):
                return None
            for victim in victim_keys:
                self._records.pop(victim, None)
                self._claims.pop(victim, None)
            fence = self._mint_fence()
            self._records[key] = SessionRecord(key, reservation.scope, snapshot_payload, record_payload)
            self._claims[key] = _MemoryLease(reservation.owner, fence, self._clock() + lease_seconds)
            self._admissions.pop(reservation.scope, None)
            return ClaimToken(key, reservation.owner, fence)

    async def abandon(self, reservation: AdmissionToken) -> bool:
        async with self._lock:
            if not self._matches(self._admissions.get(reservation.scope), reservation.owner, reservation._fence):
                return False
            self._admissions.pop(reservation.scope, None)
            return True

    def _active_claim(self, token: ClaimToken) -> _MemoryLease | None:
        current = self._claims.get(token.key)
        if not self._matches(current, token.owner, token._fence):
            return None
        assert current is not None
        return current if current.expires_at > self._clock() else None

    def _active_admission(self, token: AdmissionToken) -> _MemoryLease | None:
        current = self._admissions.get(token.scope)
        if not self._matches(current, token.owner, token._fence):
            return None
        assert current is not None
        return current if current.expires_at > self._clock() else None

    def _valid_retirement(self, scope: str, key: str, victims: set[str]) -> bool:
        if self._records.get(key) is not None and key not in victims:
            return False
        return all((record := self._records.get(victim)) is None or record.scope == scope for victim in victims)

    def _ordered_records(self) -> tuple[SessionRecord, ...]:
        return tuple(self._records[key] for key in sorted(self._records))

    def _mint_fence(self) -> int:
        self._next_fence += 1
        return self._next_fence

    @staticmethod
    def _matches(current: _MemoryLease | None, owner: str, fence: int) -> bool:
        return current is not None and current.owner == owner and current.fence == fence


@dataclass(slots=True)
class _MemoryValue:
    payload: str
    version: int
    ttl_seconds: float | None
    expires_at: float | None


class MemoryScopedStore:
    """Keep encoded slot values in memory, keyed by the actual hashable scope.

    Values still pass through the codec on every write and read, matching SQL storage.
    """

    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._values: dict[tuple[str, Hashable], _MemoryValue] = {}
        self._clock = clock
        self._lock = asyncio.Lock()

    async def get[S: Hashable, V](self, slot: Slot[S, V], scope: S, *, touch: bool = False) -> V | None:
        key = (slot.name, scope)
        async with self._lock:
            value = self._values.get(key)
            if value is None or self._expired(value.expires_at):
                return None
            if touch and value.ttl_seconds is not None:
                value.expires_at = self._clock() + value.ttl_seconds
            stored = _StoredValue(value.payload, value.version, value.ttl_seconds, value.expires_at)
        return _decode(slot, stored)

    async def put[S: Hashable, V](
        self,
        slot: Slot[S, V],
        scope: S,
        value: V,
        *,
        ttl: timedelta | None = None,
    ) -> None:
        payload = slot.codec.encode(value)
        if not isinstance(payload, str):
            msg = "slot codec encode() must return a string"
            raise TypeError(msg)
        ttl_seconds = _effective_ttl(slot, ttl)
        expires_at = None if ttl_seconds is None else self._clock() + ttl_seconds
        async with self._lock:
            self._values[(slot.name, scope)] = _MemoryValue(payload, slot.version, ttl_seconds, expires_at)

    async def delete[S: Hashable, V](self, slot: Slot[S, V], scope: S) -> bool:
        async with self._lock:
            return self._values.pop((slot.name, scope), _MISSING) is not _MISSING

    async def purge(self) -> int:
        now = self._clock()
        async with self._lock:
            expired = [
                key for key, value in self._values.items() if value.expires_at is not None and value.expires_at <= now
            ]
            for key in expired:
                del self._values[key]
            return len(expired)

    def _expired(self, expires_at: float | None) -> bool:
        return expires_at is not None and expires_at <= self._clock()
