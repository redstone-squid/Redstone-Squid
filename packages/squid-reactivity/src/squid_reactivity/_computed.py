"""Cache derived values and validate them against their inputs.

For a synchronous property, follow _Computed.__get__ to _ComputedNode.read().
The descriptor lives on the model class. Each instance gets its own node,
which selects a _ComputedCache for the current reader.

    _ComputedNode._committed            one cache for committed state
    _TransactionEngine.computed_caches  one per node and read policy

The node validates the cache's inputs on demand. A new set of inputs can
produce the same result, in which case readers see the same version.

A resource can outlive a transaction's cache. _ComputedInput keeps the
result the loader saw so it can compare values across caches. An async
property delegates to a resource through _AsyncComputed.
"""

from collections.abc import Callable, Coroutine, Iterable
from dataclasses import dataclass, field
from inspect import iscoroutinefunction
from time import perf_counter_ns
from typing import Any, overload, override

from squid_reactivity._access import _CURRENT_TRANSACTION, _READ_CONSISTENCY, ReactiveStateOwner, _active
from squid_reactivity._errors import AtomicResourcePending
from squid_reactivity._runtime import _runtime
from squid_reactivity._tracking import FRAME, Dependencies, _equal, _FirstReads, _ReactiveSource, _recording, read_only
from squid_reactivity.resources import Failed, _AtomicResourceDescriptor


@overload
def computed[T](function: Callable[[Any], Coroutine[Any, Any, T]]) -> T: ...


@overload
def computed[T](function: Callable[[Any], T]) -> T: ...


def computed(function: Callable[[Any], Any]) -> Any:
    """Cache a read-only derivation and track the reactive inputs it reads.

    An async def reads as its resolved value. Unlike an atomic resource, it raises
    AtomicResourcePending while anything it depends on reloads, so readers never pair
    a new input with an old result. A failed read raises the loader's exception.

    Synchronous results are cached per transaction and read policy.
    """
    if iscoroutinefunction(function):
        return _AsyncComputed(function)
    return _Computed(function)


def _reject_assignment(descriptor: object, instance: ReactiveStateOwner, value: object) -> None:
    message = "computed properties are read-only"
    raise AttributeError(message)


class _Computed:
    """Bind a computed function to a node on each model instance."""

    __set__ = _reject_assignment

    def __init__(self, function: Callable[[Any], Any]) -> None:
        self._function = function
        # A computed can read its base implementation through super(). Each
        # descriptor needs its own cache even when their public names match.
        self._name = f"__computed_{id(self)}"
        self._label = function.__name__

    def __set_name__(self, owner: type, name: str) -> None:
        self._label = f"{owner.__name__}.{name}"

    def __get__(self, instance: ReactiveStateOwner | None, owner: type | None = None) -> Any:
        if instance is None:
            return self
        return self.node(instance).read()

    def node(self, instance: ReactiveStateOwner) -> _ComputedNode:
        """Return this computed's node on `instance`, unevaluated until something reads it."""
        node = instance.__dict__.get(self._name)
        if node is None:
            node = instance.__dict__[self._name] = _ComputedNode(self._function, instance, self._label)
        return node


class _ComputedNode(_ReactiveSource):
    """Assign versions to results across all views of this property."""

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
        try:
            cache = self._validated_cache()
        except Exception:
            self._record_failed_inputs()
            raise
        collector = FRAME.get().collector
        if isinstance(collector, _FirstReads):
            collector.record(_ComputedInput(self, cache.value, cache.version), cache.version)
        elif collector is not None:
            collector.record(self, cache.version)
        return cache.value

    @override
    def dependencies(self) -> Iterable[_ReactiveSource]:
        return self.current_cache().inputs.sources

    @override
    def validated_version(self) -> int:
        try:
            return self._validated_cache().version
        except Exception:
            # Cache validation only asks whether the last successful read is current.
            # A subsequent read raises the error where the reader can handle it.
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
                        recording._invalidate(self, self._label, source, int(seen), int(actual))
                    break
            else:
                cache.epoch = _runtime.epoch
                current = True
        if current:
            if recording is not None:
                recording._computation(self, "hit")
            return cache

        # Cleared before the run, not after: a body that raises must leave the node asking to
        # be recomputed rather than holding a value nothing verified.
        cache.settled = False
        cache.epoch = -1
        start = perf_counter_ns() if recording else 0
        try:
            with FRAME.get().computing(self, cache.inputs):
                # Only after the cycle check. A re-entrant read must leave the outer run's inputs
                # alone, as they are what can break the cycle.
                cache.inputs.sources = {}
                value = self._function(self.owner)
        except Exception as error:
            if recording:
                recording._computation(
                    self, "pending" if isinstance(error, AtomicResourcePending) else "failed", perf_counter_ns() - start
                )
            raise
        elapsed = perf_counter_ns() - start if recording else None
        cache.settled = True
        # Recomputing is not a write, so the epoch stays put: nothing downstream can be stale
        # from it, and bumping would make every settled node on the thread walk its sources.
        cache.epoch = _runtime.epoch
        changed = cache.version == 0 or not _equal(cache.value, value)
        if recording:
            recording._computation(self, "changed" if changed else "equal", elapsed)
        if changed:
            cache.value = value
            # Versions are unique across this node's views. Separate caches starting
            # at version 1 could otherwise make different results appear identical.
            self._version += 1
            cache.version = self._version
        return cache

    def _record_failed_inputs(self) -> None:
        """Keep a failed result or fallback sensitive to the inputs read before the error."""
        frame = FRAME.get()
        if frame.collector is None:
            return
        # A failed computed has no result version. Follow even nested computations
        # to their inputs, as revalidating one of those nodes may itself raise.
        pending: list[_ComputedNode] = [self]
        seen: set[_ComputedNode] = set()
        while pending:
            node = pending.pop()
            if node in seen:
                continue
            seen.add(node)
            for source, version in node.current_cache().inputs.sources.items():
                if isinstance(source, _ComputedNode):
                    pending.append(source)
                else:
                    frame.record(source, version)


@dataclass(slots=True)
class _ComputedCache:
    """A computed result and its dependencies in one transaction/read-policy view."""

    inputs: Dependencies = field(default_factory=Dependencies)
    value: Any = None
    version: int = 0
    settled: bool = False
    epoch: int = -1


@dataclass(frozen=True, slots=True)
class _ComputedInput(_ReactiveSource):
    """Use the node and version as the dependency key even for unhashable results."""

    node: _ComputedNode
    value: Any = field(compare=False)
    version: int

    @property
    @override
    def address(self) -> None:
        return None

    @override
    def dependencies(self) -> Iterable[_ReactiveSource]:
        return self.node.dependencies()

    @override
    def validated_version(self) -> int:
        version = self.node.validated_version()
        if self.version <= 0 or version <= 0 or version == self.version:
            return version
        if _equal(self.value, self.node.current_cache().value):
            return self.version
        return version

    @override
    def baseline(self) -> tuple[_ReactiveSource, int]:
        try:
            # Unlike a recheck, an explicit replacement needs a result to compare with later.
            cache = self.node._validated_cache()
        except AtomicResourcePending:
            return _ComputedInput(self.node, None, -1), -1
        return _ComputedInput(self.node, cache.value, cache.version), cache.version


class _AsyncComputed:
    __set__ = _reject_assignment

    def __init__(self, function: Callable[[Any], Coroutine[Any, Any, Any]]) -> None:
        async def load(owner: ReactiveStateOwner) -> Any:
            with read_only():
                return await function(owner)

        load.__name__ = function.__name__
        self.binding = _AtomicResourceDescriptor(load)

    def __set_name__(self, owner: type, name: str) -> None:
        self.binding.__set_name__(owner, name)

    def __get__(self, instance: ReactiveStateOwner | None, owner: type | None = None) -> Any:
        if instance is None:
            return self
        bound = self.binding.__get__(instance, owner)
        # Suspend the entire derivation so a new input cannot be paired with an old result.
        if bound.pending:
            raise AtomicResourcePending(bound)
        status = bound.status
        if isinstance(status, Failed):
            raise status.error
        return status.value
