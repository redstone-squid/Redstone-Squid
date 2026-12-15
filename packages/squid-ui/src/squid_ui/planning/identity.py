"""Fingerprint layout content for planning caches and remembered page positions.

Equivalent authored values should keep their identity across renders even when
their Python objects and callbacks are new. Fingerprints therefore describe
dataclass fields and container contents, replacing callbacks with a fixed marker.
They identify content, not which live handler should receive an event.
IdentityCache memoizes work keyed by the identity of a retained input instead.
"""

import json
import sys
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, fields, is_dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from pathlib import PurePath
from string.templatelib import Template
from uuid import UUID
from weakref import WeakKeyDictionary

from squid_ui._fingerprints import digest_parts
from squid_ui.authoring.semantic import Contextual
from squid_ui.content.text import Text
from squid_ui.native import NativeValue
from squid_ui.pages import RoutedPage


@dataclass(frozen=True, slots=True)
class CacheStats:
    hits: int
    misses: int
    entries: int
    retained_bytes: int
    evictions: int


class IdentityCache[ValueT]:
    """Keep keys alive to prevent ID recycling; callers own admission and byte estimates."""

    def __init__(self, *, capacity: int = 4096, max_bytes: int = 4 * 1024 * 1024) -> None:
        if capacity < 1 or max_bytes < 1:
            message = "cache bounds must be positive"
            raise ValueError(message)
        self.capacity, self.max_bytes = capacity, max_bytes
        self._entries: OrderedDict[int, tuple[object, ValueT, int]] = OrderedDict()
        self._bytes = self._hits = self._misses = self._evictions = 0

    def get(self, key: object) -> ValueT | None:
        entry = self._entries.get(id(key))
        if entry is None:
            self._misses += 1
            return None
        self._hits += 1
        self._entries.move_to_end(id(key))
        return entry[1]

    def put(self, key: object, value: ValueT, *, weight: int) -> None:
        if weight > self.max_bytes:
            return
        old = self._entries.pop(id(key), None)
        if old is not None:
            self._bytes -= old[2]
        self._entries[id(key)] = (key, value, weight)
        self._bytes += weight
        while len(self._entries) > self.capacity or self._bytes > self.max_bytes:
            _, (_, _, removed) = self._entries.popitem(last=False)
            self._bytes -= removed
            self._evictions += 1

    def snapshot(self) -> CacheStats:
        return CacheStats(self._hits, self._misses, len(self._entries), self._bytes, self._evictions)

    def clear(self) -> None:
        self._entries.clear()
        self._bytes = 0


@dataclass(frozen=True, slots=True)
class _Digest:
    value: bytes
    weight: int
    immutable: bool


FingerprintCache = IdentityCache[_Digest]


def stable_fingerprint(
    values: Sequence[object], *, consume: Callable[[], None] | None = None, cache: FingerprintCache | None = None
) -> str:
    """Hash logical structure using child digests, with optional immutable-subtree reuse.

    Hashes identify content, never authority or callback equivalence. Cached and cold
    calls produce the same digest. The digest format is internal, not a scene protocol.
    """
    return _digest(values, consume, cache).value.hex()


def planning_fingerprints(
    document: object, options: object, *, consume: Callable[[], None], cache: FingerprintCache | None
) -> tuple[str, str]:
    """Fingerprint (document,) and (document, options) with one budgeted document traversal."""
    consume()  # The enclosing sequence in the partition key.
    content = _digest(document, consume, cache).value
    settings = _digest(options, consume, cache).value
    return digest_parts((b"sequence", content)).hex(), digest_parts((b"sequence", content, settings)).hex()


@dataclass(frozen=True, slots=True)
class _RecordShape:
    tag: bytes
    fields: tuple[tuple[str, bytes], ...]
    cacheable: bool


_record_shapes: WeakKeyDictionary[type, _RecordShape] = WeakKeyDictionary()


def _digest(value: object, consume: Callable[[], None] | None, cache: FingerprintCache | None) -> _Digest:
    if consume is not None:
        consume()
    if cache is not None and (cached := cache.get(value)) is not None:
        return cached
    original = value
    immutable = True
    parts: list[bytes] = []
    weight = sys.getsizeof(value) + 128

    def child(item: object) -> None:
        nonlocal immutable, weight
        result = _digest(item, consume, cache)
        parts.append(result.value)
        weight += result.weight
        immutable &= result.immutable

    if callable(value):
        tag = b"callback"
        immutable = False
    elif isinstance(value, Enum):
        tag = b"enum"
        immutable = False
        child(value.value)
    elif isinstance(value, Template | Text):
        tag = b"text"
        immutable = type(value) is Text
        child(Text(value).structural_key())
    elif is_dataclass(value) and not isinstance(value, type):
        cls = type(value)
        shape = _record_shapes.get(cls)
        if shape is None:
            declared = fields(value)
            names = sorted(item.name for item in declared if item.metadata.get("stable_identity", True))
            shape = _RecordShape(
                b"record:" + cls.__qualname__.encode(),
                tuple((name, name.encode()) for name in names),
                len(names) == len(declared)
                and bool(getattr(getattr(cls, "__dataclass_params__", None), "frozen", False)),
            )
            _record_shapes[cls] = shape
        tag = shape.tag
        immutable = shape.cacheable and not hasattr(value, "__dict__")
        for name, encoded in shape.fields:
            parts.append(encoded)
            child(getattr(value, name))
    elif isinstance(value, Mapping):
        tag = b"mapping"
        immutable = False
        for key, item in sorted(value.items(), key=lambda pair: str(pair[0])):
            parts.append(str(key).encode())
            child(item)
    elif isinstance(value, set | frozenset):
        tag = b"set"
        immutable = type(value) is frozenset
        for item in value:
            child(item)
        parts.sort()
    elif isinstance(value, Sequence) and not isinstance(value, str | bytes):
        tag = b"sequence"
        immutable = type(value) is tuple
        for item in value:
            child(item)
    elif isinstance(value, date | time):
        tag = type(value).__qualname__.encode()
        parts.append(value.isoformat().encode())
        immutable = type(value) is date
        if isinstance(value, datetime | time):
            # A user-defined timezone can change a local time's offset or name.
            parts.append((value.tzname() or "").encode())
    elif isinstance(value, Decimal | timedelta | PurePath):
        tag = type(value).__qualname__.encode()
        immutable = type(value) in (Decimal, timedelta)
        parts.append(str(value).encode())
    elif isinstance(value, UUID):
        tag = b"uuid"
        immutable = type(value) is UUID
        parts.append(value.bytes)
    elif isinstance(value, bytes):
        tag = b"bytes"
        immutable = type(value) is bytes
        parts.append(value)
    elif isinstance(value, str | int | float | bool) or value is None:
        tag = b"scalar"
        immutable = type(value) in (str, int, float, bool, type(None))
        parts.append(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())
    else:
        tag = b"opaque:" + type(value).__qualname__.encode()
        immutable = False
    result = _Digest(digest_parts((tag, *parts)), weight, immutable)
    if cache is not None and result.immutable:
        cache.put(original, result, weight=result.weight)
    return result


class PreparationKind(Enum):
    STATIC = "static"
    LIVE = "live"
    CONTEXTUAL = "contextual"

    @classmethod
    def of(cls, root: object) -> PreparationKind:
        """Classify a snapshot once. Contextual nodes also require live preparation."""
        live = False

        def contextual(value: object) -> bool:
            nonlocal live
            if isinstance(value, Contextual):
                return True
            if not live and (
                isinstance(value, RoutedPage) or (isinstance(value, NativeValue) and value.semantics.traits(value).live)
            ):
                live = True
            return False

        if _contains(root, contextual):
            return cls.CONTEXTUAL
        return cls.LIVE if live else cls.STATIC


def has_routed_page(value: object) -> bool:
    """Whether an authored tree contains external page-route factories."""
    return _contains(value, lambda item: isinstance(item, RoutedPage))


def _contains(value: object, matches: Callable[[object], bool]) -> bool:
    if matches(value):
        return True
    if callable(value) or isinstance(value, str | bytes):
        return False
    if is_dataclass(value) and not isinstance(value, type):
        return any(_contains(getattr(value, item.name), matches) for item in fields(value))
    if isinstance(value, Mapping):
        return any(_contains(item, matches) for item in value.values())
    if isinstance(value, Sequence):
        return any(_contains(item, matches) for item in value)
    return False
