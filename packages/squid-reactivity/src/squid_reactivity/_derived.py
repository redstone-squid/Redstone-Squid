"""Validate synchronous computed values in the current transaction and read policy."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from time import perf_counter_ns
from typing import Any, override

from squid_reactivity._access import _CURRENT_TRANSACTION, _READ_CONSISTENCY, ReactiveStateOwner, _active
from squid_reactivity._errors import _AtomicResourcePending
from squid_reactivity._evaluation import FRAME, computing
from squid_reactivity._runtime import _runtime
from squid_reactivity._trace import Computation, _recording
from squid_reactivity._tracking import Dependencies, _equal, _ReactiveSource


class _ComputedProperty:
    """Prevent instance assignments from shadowing either kind of computation."""

    def __set__(self, instance: ReactiveStateOwner, value: object) -> None:
        message = "computed properties are read-only"
        raise AttributeError(message)


@dataclass(slots=True)
class _ComputedCache:
    """A computed result and its dependencies in one transaction/read-policy view."""

    inputs: Dependencies = field(default_factory=Dependencies)
    value: Any = None
    version: int = 0
    settled: bool = False
    epoch: int = -1


class _Derived(_ReactiveSource):
    """Track one model's computed value in committed and transaction-local views."""

    __slots__ = ("_committed", "_function", "_label", "_version", "owner")

    def __init__(self, function: Callable[[Any], Any], owner: ReactiveStateOwner, label: str) -> None:
        self._function = function
        self._label = label
        self.owner = owner
        self._committed = _ComputedCache()
        self._version = 0

    @override
    def __str__(self) -> str:
        return self._label

    @property
    @override
    def address(self) -> None:
        return None

    def read(self) -> Any:
        cache = self._validated_cache()
        collector = FRAME.get().collector
        if collector is not None:
            collector.record(self, cache.version)
        return cache.value

    @override
    def dependencies(self) -> Iterable[_ReactiveSource]:
        return self.current_cache().inputs.sources

    @override
    def validated_version(self) -> int:
        try:
            return self._validated_cache().version
        except _AtomicResourcePending:
            # Cache validation only asks whether the last successful read is current.
            # A subsequent read will pass the pending dependency to the renderer.
            return -1

    def current_cache(self) -> _ComputedCache:
        current = _active()
        if current is None:
            return self._committed
        key = (self, _READ_CONSISTENCY.get())
        cache = current.computed_caches.get(key)
        if cache is None:
            cache = current.computed_caches[key] = _ComputedCache()
        return cache

    def _validated_cache(self) -> _ComputedCache:
        # Inherited transactions still need the thread and lifetime checks in current_cache().
        cache = self._committed if _CURRENT_TRANSACTION.get() is None else self.current_cache()
        recording = _recording()
        current = cache.epoch == _runtime.epoch
        if not current and cache.settled:
            # Settled inputs are stable. Validate in place without adding a stack
            # frame per level of a chain or checking the trace again on a mismatch.
            for source, seen in cache.inputs.sources.items():
                actual = source.validated_version()
                if actual != seen:
                    if recording is not None:
                        recording._invalidate(self, self._label, source, seen, actual)
                    break
            else:
                cache.epoch = _runtime.epoch
                current = True
        if current:
            if recording is not None:
                recording._events.append(Computation(id(self), self._label, "hit"))
            return cache

        # Cleared before the run, not after: a body that raises must leave the node asking to
        # be recomputed rather than holding a value nothing verified.
        cache.settled = False
        cache.epoch = -1
        cache.inputs.sources = {}
        start = perf_counter_ns() if recording else 0
        try:
            with computing(self, cache.inputs):
                value = self._function(self.owner)
        except Exception as error:
            if recording:
                recording._events.append(
                    Computation(
                        id(self),
                        self._label,
                        "pending" if isinstance(error, _AtomicResourcePending) else "failed",
                        perf_counter_ns() - start,
                    )
                )
            raise
        elapsed = perf_counter_ns() - start if recording else None
        cache.settled = True
        # Recomputing is not a write, so the epoch stays put: nothing downstream can be stale
        # from it, and bumping would make every settled node on the thread walk its sources.
        cache.epoch = _runtime.epoch
        changed = cache.version == 0 or not _equal(cache.value, value)
        if recording:
            recording._events.append(Computation(id(self), self._label, "changed" if changed else "equal", elapsed))
        if changed:
            cache.value = value
            # Versions are unique across this node's views. Separate caches starting
            # at version 1 could otherwise make different results appear identical.
            self._version += 1
            cache.version = self._version
        return cache


class _Computed(_ComputedProperty):
    """Bind a computed function to a separate cache on each model instance."""

    def __init__(self, function: Callable[[Any], Any]) -> None:
        self._function = function
        self.public_name = function.__name__
        self._name = f"__computed_{function.__name__}"
        self._label = function.__name__

    def __set_name__(self, owner: type, name: str) -> None:
        self.public_name = name
        self._name = f"__computed_{name}"
        self._label = f"{owner.__name__}.{name}"

    def __get__(self, instance: ReactiveStateOwner | None, owner: type | None = None) -> Any:
        if instance is None:
            return self
        return self.node(instance).read()

    def node(self, instance: ReactiveStateOwner) -> _Derived:
        """Return this computed's node on `instance`, unevaluated until something reads it."""
        node = instance.__dict__.get(self._name)
        if node is None:
            node = instance.__dict__[self._name] = _Derived(self._function, instance, self._label)
        return node
