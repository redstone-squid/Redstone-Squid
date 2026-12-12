"""Capture reactive dependencies and check whether their versions still match.

A capture records the sources read by a computation. Dependencies can validate
those versions or find the addresses a consumer needs to subscribe to.
"""

from collections.abc import Callable, Generator, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from squid_reactivity._frame import FRAME
from squid_reactivity._trace import _recording

if TYPE_CHECKING:
    from squid_reactivity.topics import DependencyAddress


class _ReactiveSource(Protocol):
    """A versioned value with explicit upstream dependencies and a notification address.

    Validation may change the dependency graph without changing the value's version.
    Address traversal therefore follows the live graph after validation.
    """

    __slots__ = ()

    @property
    def address(self) -> DependencyAddress | None: ...

    def dependencies(self) -> Iterable[_ReactiveSource]: ...

    def validated_version(self) -> int:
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

    sources: dict[_ReactiveSource, int] = field(default_factory=dict)

    def record(self, source: _ReactiveSource, version: int) -> None:
        """Keep the last version read from each source."""
        self.sources[source] = version

    def _changes(self) -> Iterator[tuple[_ReactiveSource, int, int]]:
        # Validation can re-enter a load that is still recording reads.
        for source, seen in tuple(self.sources.items()):
            actual = source.validated_version()
            if actual != seen:
                yield source, seen, actual

    def current(self) -> bool:
        """Stop at the first changed input, since validation may run user code."""
        return self._current(self, "Dependencies")

    def _current(self, target: object, name: str) -> bool:
        for source, seen, actual in self._changes():
            if recording := _recording():
                recording._invalidate(target, name, source, seen, actual)
            return False
        return True

    def changed(self) -> tuple[_ReactiveSource, ...]:
        """Validate all direct inputs and return changed sources in read order."""
        return tuple(source for source, _, _ in self._changes())

    def rebased(self) -> Dependencies:
        """Take a fresh baseline for the same inputs without changing this capture."""
        return Dependencies({source: source.validated_version() for source in tuple(self.sources)})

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


@contextmanager
def capture_reads() -> Generator[Dependencies]:
    """Collect direct reactive dependencies without changing write permissions.

    Nested captures record their own reads. Computed values and resources remain
    direct dependencies; their upstream notification addresses are resolved on demand.
    """
    dependencies = Dependencies()
    with FRAME.set(FRAME.get()._replace(collector=dependencies, loading=None)):
        yield dependencies


@contextmanager
def observe_reads() -> Generator[Dependencies]:
    """Collect dependencies of a read-only computation."""
    dependencies = Dependencies()
    with FRAME.set(FRAME.get()._replace(read_only=object(), collector=dependencies, loading=None)):
        yield dependencies


@contextmanager
def untracked() -> Generator[None]:
    """Read reactive values without adding them to the surrounding dependency capture.

    Use this when a computation needs to sample a value without depending on its changes.
    Transaction conflict tracking is independent and remains active.
    """
    with FRAME.set(FRAME.get()._replace(collector=None)):
        yield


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
