"""Store typed values under a declared slot and an application scope.

A Slot names the kind of value and supplies its codec, schema version, and
default expiry. The scope identifies whose value it is: for example, the same
preferences slot can hold separate values for many member IDs. Store operations
encode and decode at this boundary; they do not retain live application objects.
"""

import json
import math
import re
from collections.abc import Callable, Hashable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Protocol, Self, runtime_checkable

_INVALID_TEXT = re.compile(r"[\0\ud800-\udfff]")


def _storage_text(value: object, label: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        msg = f"{label} must be a string"
        raise TypeError(msg)
    # A str subclass can bind through its own SQL adapter in SQLite.
    value = str.__str__(value)
    if not value and not allow_empty:
        msg = f"{label} must not be empty"
        raise ValueError(msg)
    if _INVALID_TEXT.search(value):
        msg = f"{label} must be UTF-8 text without NUL characters"
        raise ValueError(msg)
    return value


class StorageError(Exception):
    """Base class for storage-specific errors; validation can also raise standard exceptions."""


class SlotVersionError(StorageError, ValueError):
    """The stored version is incompatible or the store cannot write the declared version."""

    @classmethod
    def newer(cls, slot: Slot[Any, Any], stored: int | None = None) -> Self:
        detail = "" if stored is None else f" (stored version {stored})"
        return cls(f"slot {slot.name!r} is newer than declared version {slot.version}{detail}")


class SlotCodec[ValueT](Protocol):
    """Encode values as strings and decode them using the version that wrote them.

    Return UTF-8 text without NUL characters. The decoder handles older
    versions. Stores reject newer versions before calling the decoder.
    """

    def encode(self, value: ValueT) -> str: ...

    def decode(self, payload: str, version: int) -> ValueT: ...


@dataclass(frozen=True, slots=True)
class Slot[ScopeT: Hashable, ValueT]:
    """Declare a value stored under a slot name and application scope.

    The name identifies the slot across declarations. The default SQL encoding
    requires one concrete scope type per name. For mixed or custom scopes, use
    canonical strings or a stable scope_encoder that preserves Python equality.
    TTL defaults to no expiry. Durations and versions must be positive.
    PostgreSQL writes versions up to 2**31 - 1 and SQLite up to 2**63 - 1.
    """

    name: str
    codec: SlotCodec[ValueT]
    ttl: timedelta | None = None
    version: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _storage_text(self.name, "slot name"))
        if type(self.version) is not int or self.version < 1:
            msg = "slot version must be a positive integer"
            raise ValueError(msg)
        _ttl_seconds(self.ttl)

    def encode(self, value: ValueT) -> str:
        return _storage_text(self.codec.encode(value), "slot payload", allow_empty=True)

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

    Get returns None for missing, expired or stored None values. A touch renews
    the saved TTL before decoding, even if the decoder then fails. Put records
    the declared version and uses the slot TTL when no override is given.

    Get and put reject newer live versions with SlotVersionError before touching
    or replacing the row. Separate calls do not provide atomic read-modify-write.
    Delete removes any version, even an expired one, and reports whether a row
    existed. Purge returns the number of expired rows removed.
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

    By default, reads return json.loads types, so tuples become lists. For
    application types, supply an encoder and a decoder. The decoder receives
    parsed data and the stored version on every read. Migration does not rewrite
    the stored value until the next put.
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
