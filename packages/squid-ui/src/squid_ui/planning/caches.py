"""Caches a plan() caller can keep between renders: one owner's exact result and shared partition hints."""

from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from squid_ui import scene
from squid_ui.planning.composition import OccurrenceId
from squid_ui.planning.identity import FingerprintCache
from squid_ui.planning.result import PlanMetrics, PlanResult, PlanReuse
from squid_ui.presentation_state import PresentationState


@dataclass(frozen=True, slots=True)
class _Generation[BodyT: scene.Body]:
    source: object
    environment: object
    presentation: PresentationState
    revision: int
    result: PlanResult[BodyT]


@dataclass(frozen=True, slots=True)
class ExactPlanCacheStats:
    hits: int
    misses: int
    last_miss: str | None


class PreparedFragmentCache:
    """One mounted planner's most recently used callback-free subtree preparations."""

    def __init__(self) -> None:
        self._entries: OrderedDict[tuple[type, tuple[str, ...]], object] = OrderedDict()

    def get[T](self, kind: type[T], path: tuple[str, ...]) -> T | None:
        slot = kind, path
        entry = self._entries.get(slot)
        if isinstance(entry, kind):
            self._entries.move_to_end(slot)
            return entry
        return None

    def put(self, path: tuple[str, ...], entry: object) -> None:
        slot = type(entry), path
        self._entries[slot] = entry
        self._entries.move_to_end(slot)
        if len(self._entries) > 128:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        self._entries.clear()


class ExactPlanCache[BodyT: scene.Body = Any]:
    """Coordinate exact reuse without confusing computed output with delivered output.

    A failed delivery may reuse the candidate computation, but only commit advances
    the displayed generation.

    `reuse=False` plans every render cold, as a reference path with the same staging
    and commit lifecycle: no exact replay, no retained-allocation reuse, no partition
    hints, and no fingerprint memo.
    """

    def __init__(self, *, reuse: bool = True) -> None:
        self.reuse = reuse
        self._hits = self._misses = 0
        self._last_miss: str | None = None
        self.fingerprints = FingerprintCache()
        self.prepared_fragments = PreparedFragmentCache()
        self._pending: _Generation[BodyT] | None = None
        self._committed: _Generation[BodyT] | None = None

    @property
    def committed(self) -> PlanResult[BodyT] | None:
        return None if self._committed is None else self._committed.result

    def replay(self, source: object, environment: object, session: PresentationState) -> PlanResult[BodyT] | None:
        self._misses += 1
        self._last_miss = "disabled" if not self.reuse else "source"
        if not self.reuse:
            return None
        for generation in (self._pending, self._committed):
            if generation is None or generation.source is not source:
                continue
            if generation.environment != environment:
                self._last_miss = "environment"
                continue
            if generation.presentation is not session or generation.revision != session.revision:
                self._last_miss = "presentation"
                continue
            self._hits += 1
            self._misses -= 1
            self._last_miss = None
            result = replace(generation.result, metrics=PlanMetrics(cache_hit=True, reuse=PlanReuse.EXACT))
            self._pending = replace(generation, result=result)
            return result
        return None

    def stage(self, source: object, environment: object, session: PresentationState, result: PlanResult[BodyT]) -> None:
        self._pending = _Generation(source, environment, session, session.revision, result)

    def commit(self, result: PlanResult[BodyT], session: PresentationState) -> None:
        """Accept only the candidate actually presented, after its session updates apply."""
        pending = self._pending
        if pending is not None and pending.result is result and pending.presentation is session:
            self._committed = replace(pending, revision=session.revision)
        else:
            # Spread planning or a superseded candidate has no matching exact input.
            self._committed = None
        self._pending = None

    def statistics(self) -> ExactPlanCacheStats:
        return ExactPlanCacheStats(self._hits, self._misses, self._last_miss)

    def clear(self) -> None:
        self._pending = self._committed = None
        self.fingerprints.clear()
        self.prepared_fragments.clear()


class PartitionHintCache:
    """Retain bounded, callback-free partition hints for shared composition.

    A hint suggests page boundaries; the planner certifies them against current
    content and target limits. Writes enforce capacity, evicting least-used hints.
    """

    def __init__(self, capacity: int = 32) -> None:
        if capacity < 1:
            message = "partition hint cache capacity must be positive"
            raise ValueError(message)
        self.capacity = capacity
        self._partitions: OrderedDict[str, Mapping[OccurrenceId, tuple[int, ...]]] = OrderedDict()

    def partition_hint(self, key: str) -> Mapping[OccurrenceId, tuple[int, ...]] | None:
        """Return prior cuts as a search hint, never as a certificate of feasibility."""
        try:
            cuts = self._partitions[key]
        except KeyError:
            return None
        self._partitions.move_to_end(key)
        return cuts

    def remember_partitions(self, key: str, cuts: Mapping[OccurrenceId, tuple[int, ...]]) -> None:
        self._partitions[key] = MappingProxyType(dict(cuts))
        self._partitions.move_to_end(key)
        while len(self._partitions) > self.capacity:
            self._partitions.popitem(last=False)

    def __len__(self) -> int:
        return len(self._partitions)
