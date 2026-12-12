"""Capture reactive dependencies and check whether their versions still match.

A capture records the sources read by a computation. Dependencies can validate
those versions or find the addresses a consumer needs to subscribe to.
"""

from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, NamedTuple, Protocol, override

from squid_reactivity._errors import ReactiveCycleError

if TYPE_CHECKING:
    from squid_reactivity.diagnostics import Recording
    from squid_reactivity.topics import DependencyAddress


@dataclass(slots=True)
class _RecordingScope:
    # Clear this shared reference on exit, including in contexts copied by child tasks.
    current: Recording | None


_RECORDING: ContextVar[_RecordingScope | None] = ContextVar("squid_reactivity_recording", default=None)


def _recording() -> Recording | None:
    scope = _RECORDING.get()
    return None if scope is None else scope.current


class AsyncBinding[StatusT](Protocol):
    """An observed asynchronous value whose loader runs in the caller's task."""

    __slots__ = ()

    @property
    def pending(self) -> bool: ...

    async def resolve(self) -> StatusT:
        """Start or join work and return its status instead of unwrapping its value."""
        ...


@dataclass(slots=True, eq=False)
class _WriteVersion:
    """Identify one staged write by identity, even after it publishes.

    The number is provisional until commit. Two transactions can propose the
    same number for different writes, so graph validation compares tokens.
    """

    number: int

    def __int__(self) -> int:
        return self.number


type _Revision = int | _WriteVersion


class EvaluationFrame(NamedTuple):
    collector: Dependencies | None = None
    loading: object | None = None
    bindings: list[AsyncBinding[object]] | None = None
    stack: tuple[object, ...] = ()
    read_only: object | None = None

    def record(self, source: _ReactiveSource, version: _Revision) -> None:
        # A load reading its own status would invalidate itself on installation.
        if self.collector is not None and self.loading is not source:
            self.collector.record(source, version)

    def cycle_path(self, node: object) -> tuple[str, ...] | None:
        """Return the cycle ending at ``node``, or None if it is not already active.

        The path starts at the first occurrence of the node and repeats it at the
        end. Callers that led into the cycle are excluded from the diagnostic.
        """
        remaining = iter(self.stack)
        for entered in remaining:
            if entered is node:
                return (str(node), *map(str, remaining), str(node))
        return None

    def entering(self, node: object) -> tuple[object, ...]:
        """Extend the active stack, reporting a cycle before re-entry."""
        if path := self.cycle_path(node):
            raise ReactiveCycleError(path)
        return (*self.stack, node)

    def settling(self, node: object) -> Token[EvaluationFrame]:
        return FRAME.set(self._replace(stack=self.entering(node)))

    def collecting(
        self, inputs: Dependencies, *, loading: object | None = None, readonly: bool = False
    ) -> Token[EvaluationFrame]:
        return FRAME.set(
            self._replace(collector=inputs, loading=loading, read_only=object() if readonly else self.read_only)
        )

    def computing(self, node: object, inputs: Dependencies) -> Token[EvaluationFrame]:
        return FRAME.set(EvaluationFrame(inputs, None, self.bindings, self.entering(node), object()))

    def delivering(self) -> Token[EvaluationFrame]:
        """Run listeners outside the caller's dependency capture and write restrictions."""
        return FRAME.set(self._replace(collector=None, loading=None, read_only=None))

    def observe(self, binding: AsyncBinding[object]) -> None:
        if self.bindings is not None:
            self.bindings.append(binding)


_EMPTY = EvaluationFrame()
FRAME = ContextVar("squid_reactivity_evaluation", default=_EMPTY)


@contextmanager
def read_only() -> Generator[None]:
    """Reject reactive writes, except initialization of objects created in this scope.

    Nested scopes cannot initialize objects belonging to an outer scope. Dependency
    capture is independent: use capture_reads() to collect reads as well.
    """
    with FRAME.set(FRAME.get()._replace(read_only=object())):
        yield


@contextmanager
def untracked() -> Generator[None]:
    """Read reactive values without adding them to the surrounding dependency capture.

    Use this when a computation needs to sample a value without depending on its changes.
    Transaction conflict tracking is independent and remains active.
    """
    with FRAME.set(FRAME.get()._replace(collector=None, loading=None)):
        yield


@contextmanager
def observe_async_bindings() -> Generator[list[AsyncBinding[object]]]:
    """Collect asynchronous bindings accessed inside this scope without starting them.

    A caller can resolve pending bindings after a synchronous computation finishes,
    then run the computation again with its asynchronous inputs available.
    """
    observed: list[AsyncBinding[object]] = []
    with FRAME.set(FRAME.get()._replace(bindings=observed)):
        yield observed


class _ReactiveSource(Protocol):
    """A versioned value with explicit upstream dependencies and a notification address.

    Validation may change the dependency graph without changing the value's version.
    Address traversal therefore follows the live graph after validation.
    """

    __slots__ = ()

    @property
    def address(self) -> DependencyAddress | None: ...

    def dependencies(self) -> Iterable[_ReactiveSource]: ...

    def baseline(self) -> tuple[_ReactiveSource, _Revision]:
        """Capture a dependency for an authoritative replacement."""
        return self, self.validated_version()

    def validated_version(self) -> _Revision:
        """Validate dependencies synchronously and return the resulting version.

        Computed values may recompute; resources may become pending. This method
        never starts asynchronous work. Cells and `Signal`s simply return their
        current version, including staged changes where applicable.
        """
        ...


@dataclass(slots=True)
class Dependencies:
    """Record sources and versions read within one dependency-capture scope.

    Computed values and resources remain direct dependencies rather than being flattened
    into their inputs. Address discovery traverses those inputs to find subscription
    sources. watch() adds a topic dependency even though that topic has no stored value.
    """

    sources: dict[_ReactiveSource, _Revision] = field(default_factory=dict)

    def record(self, source: _ReactiveSource, version: _Revision) -> None:
        """Keep the last version read from each source."""
        self.sources[source] = version

    def current(self) -> bool:
        """Stop at the first changed input, since validation may run user code."""
        return self._current(self, "Dependencies")

    def _current(self, target: object, name: str) -> bool:
        # A load or capture may still be recording reads during validation.
        for source, seen in tuple(self.sources.items()):
            actual = source.validated_version()
            if actual != seen:
                if recording := _recording():
                    recording._invalidate(target, name, source, int(seen), int(actual))
                return False
        return True

    def changed(self) -> tuple[_ReactiveSource, ...]:
        """Validate all direct inputs and return changed sources in read order."""
        return tuple(source for source, seen in tuple(self.sources.items()) if source.validated_version() != seen)

    def rebased(self) -> Dependencies:
        """Take a fresh baseline for the same inputs without changing this capture."""
        return Dependencies(dict(source.baseline() for source in tuple(self.sources)))

    def addresses(self) -> tuple[DependencyAddress, ...]:
        """Every addressed cell this run reached, deduplicated, in read order.

        Anything with sources of its own is walked rather than re-run -- a cached computed, a
        settled resource. It did not read its sources again, but a reader that used its value
        still depends on every one of them, so a topic watched two loaders down is still this
        consumer's dependency. One that carries an address of its own contributes that too.
        """
        found: list[DependencyAddress] = []
        seen: set[int] = set()

        def walk(sources: Iterable[_ReactiveSource]) -> None:
            for source in sources:
                identity = id(source)
                if identity in seen:
                    continue
                seen.add(identity)
                address = source.address
                if address is not None:
                    found.append(address)
                walk(source.dependencies())

        walk(self.sources)
        return tuple(found)


@dataclass(slots=True)
class _LoadInputs(Dependencies):
    """Keep the first version so a second read after an await cannot hide a change."""

    @override
    def record(self, source: _ReactiveSource, version: _Revision) -> None:
        self.sources.setdefault(source, version)


@contextmanager
def capture_reads() -> Generator[Dependencies]:
    """Collect direct reactive dependencies without changing write permissions.

    Nested captures record their own reads. Computed values and resources remain
    direct dependencies; their upstream notification addresses are resolved on demand.
    """
    dependencies = Dependencies()
    with FRAME.get().collecting(dependencies):
        yield dependencies


@contextmanager
def observe_reads() -> Generator[Dependencies]:
    """Collect dependencies of a read-only computation."""
    dependencies = Dependencies()
    with FRAME.get().collecting(dependencies, readonly=True):
        yield dependencies


def addresses(read: Callable[[], object]) -> tuple[DependencyAddress, ...]:
    """Return the addresses read by a callable, raising if none are found.

    For example, ``addresses(lambda: preferences.theme)`` returns the address
    of that field. Reads through computed values include their source
    addresses. The callable runs as a read-only computation.
    """
    with observe_reads() as observation:
        read()
    found = observation.addresses()
    if not found:
        message = (
            "addresses() read no reactive state: the callable must read at least one state() "
            "field on a Reactive object, directly or through a computed."
        )
        raise ValueError(message)
    return found


def _equal(left: object, right: object) -> bool:
    """Compare values, treating an equality-check failure as a difference."""
    if left is right:
        return True
    try:
        # Equality on third-party objects can return a non-boolean result.
        return bool(left == right)  # pyrefly: ignore[unnecessary-type-conversion]
    except Exception:
        return False
