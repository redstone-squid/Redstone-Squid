"""Store typed values under a declared slot and an application scope.

A Slot names the kind of value and supplies its codec, schema version, and
default expiry. The scope identifies whose value it is: for example, the same
preferences slot can hold separate values for many member IDs. Store operations
encode and decode at this boundary; they do not retain live application objects.
"""

import json
import math
from collections.abc import Callable, Hashable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Protocol, Self, runtime_checkable


class StorageError(Exception):
    """Base class for storage-specific errors; validation can also raise standard exceptions."""


class SlotVersionError(StorageError, ValueError):
    """The stored slot version is invalid or newer than this declaration."""

    @classmethod
    def newer(cls, slot: Slot[Any, Any], stored: int | None = None) -> Self:
        detail = "" if stored is None else f" (stored version {stored})"
        return cls(f"slot {slot.name!r} is newer than declared version {slot.version}{detail}")


class SlotCodec[ValueT](Protocol):
    """Encode values as strings and decode them using the version that wrote them.

    The decoder handles migrations from older versions. The store rejects values newer
    than the reading slot declaration before calling the decoder.
    """

    def encode(self, value: ValueT) -> str: ...

    def decode(self, payload: str, version: int) -> ValueT: ...


@dataclass(frozen=True, slots=True)
class Slot[ScopeT: Hashable, ValueT]:
    """Declare a value stored under a slot name and application scope.

    The name identifies the slot across declarations. The default SQL encoding
    requires one concrete scope type per name. For mixed or custom scopes, use
    canonical strings or a stable scope_encoder that preserves Python equality.
    TTL defaults to no expiry. A configured duration and version must be positive.
    """

    name: str
    codec: SlotCodec[ValueT]
    ttl: timedelta | None = None
    version: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            msg = "slot name must be a non-empty string"
            raise ValueError(msg)
        if type(self.version) is not int or self.version < 1:
            msg = "slot version must be a positive integer"
            raise ValueError(msg)
        _ttl_seconds(self.ttl)

    def encode(self, value: ValueT) -> str:
        payload = self.codec.encode(value)
        if not isinstance(payload, str):
            msg = "slot codec encode() must return a string"
            raise TypeError(msg)
        return payload

    def check_version(self, version: int) -> None:
        """Check compatibility before decoding, extending or replacing a live row."""
        if type(version) is not int or version < 1:
            msg = "stored slot version must be a positive integer"
            raise SlotVersionError(msg)
        if version > self.version:
            raise SlotVersionError.newer(self, version)

    def decode(self, payload: str, version: int) -> ValueT:
        self.check_version(version)
        return self.codec.decode(payload, version)

    def ttl_seconds(self, override: timedelta | None = None) -> float | None:
        return _ttl_seconds(self.ttl if override is None else override)


@runtime_checkable
class ScopedStore(Protocol):
    """Store encoded values by slot name and application scope.

    Get returns None for missing or expired values, so a stored None is indistinguishable
    from absence. Touch extends a live value by the TTL saved with that value. Expired
    rows remain until deleted, overwritten, or purged.

    Put uses the slot's default TTL when its ttl argument is None and records the slot's
    current version. Decode may migrate older versions. Get and put reject newer live
    versions with SlotVersionError without extending or replacing the row.
    Separate get and put calls do not provide atomic read-modify-write semantics.
    Delete reports whether a row existed, including an expired row; purge counts removed
    expired rows.
    """

    async def get[S: Hashable, V](self, slot: Slot[S, V], scope: S, *, touch: bool = False) -> V | None: ...

    async def put[S: Hashable, V](
        self,
        slot: Slot[S, V],
        scope: S,
        value: V,
        *,
        ttl: timedelta | None = None,
    ) -> None: ...

    async def delete[S: Hashable, V](self, slot: Slot[S, V], scope: S) -> bool: ...

    async def purge(self) -> int: ...


def _ttl_seconds(ttl: timedelta | None) -> float | None:
    if ttl is None:
        return None
    seconds = ttl.total_seconds()
    if not math.isfinite(seconds) or seconds <= 0:
        msg = "slot TTL must be a finite positive duration"
        raise ValueError(msg)
    return seconds


@dataclass(frozen=True, slots=True)
class JsonSlotCodec[ValueT]:
    """Store finite JSON values with string object keys.

    Use encoder to convert an application value to JSON data. The decoder receives
    parsed data and its stored version, including for current-version reads.
    Migrating on read leaves the stored row unchanged until the next put.
    """

    decoder: Callable[[Any, int], ValueT] | None = None
    encoder: Callable[[ValueT], object] | None = field(default=None, kw_only=True)

    @staticmethod
    def _finite_float(value: str) -> float:
        number = float(value)
        if not math.isfinite(number):
            msg = "JSON numbers must be finite"
            raise ValueError(msg)
        return number

    @classmethod
    def _check_keys(cls, value: object) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str):
                    msg = "JSON object keys must be strings"
                    raise TypeError(msg)
                cls._check_keys(item)
        elif isinstance(value, list | tuple):
            for item in value:
                cls._check_keys(item)

    def encode(self, value: ValueT) -> str:
        data = self.encoder(value) if self.encoder is not None else value
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)
        # dumps detects cycles but silently converts numeric keys to strings.
        self._check_keys(data)
        return payload

    def decode(self, payload: str, version: int) -> ValueT:
        value = json.loads(payload, parse_constant=self._finite_float, parse_float=self._finite_float)
        if self.decoder is None:
            return value
        return self.decoder(value, version)


__all__ = [
    "JsonSlotCodec",
    "ScopedStore",
    "Slot",
    "SlotCodec",
    "SlotVersionError",
    "StorageError",
]
