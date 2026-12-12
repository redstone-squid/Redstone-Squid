"""Capture reactive dependencies and check whether their versions still match.

A capture records the sources read by a computation. Dependencies can validate
those versions or find the addresses a consumer needs to subscribe to.
"""

from collections.abc import Callable, Generator, Iterable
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


def _inputs_current(target: object, name: str, inputs: Iterable[tuple[_ReactiveSource, int]]) -> bool:
    """Stop at the first mismatch. Further validation could run more user code."""
    for source, seen in inputs:
        actual = source.validated_version()
        if actual != seen:
            if recording := _recording():
                recording._invalidate(target, name, source, seen, actual)
            return False
    return True


class _DependencyCollector(Protocol):
    """Receive source versions observed by a computation or asynchronous load."""

    __slots__ = ()

    sources: dict[_ReactiveSource, int]


@dataclass(slots=True)
class Dependencies(_DependencyCollector):
    """Record sources and versions read within one dependency-capture scope.

    Computed values and resources remain direct dependencies rather than being flattened
    into their inputs. Address discovery traverses those inputs to find subscription
    sources. watch() adds a topic dependency even though that topic has no stored value.
    """

    sources: dict[_ReactiveSource, int] = field(default_factory=dict)

    def current(self) -> bool:
        """Whether every directly observed reactive source still yields the seen version.

        Validating a computed here preserves its version when its value is unchanged: an upstream write that
        recomputes to the same value leaves the computed's version unchanged and therefore does
        not invalidate a cached pure projection.
        """
        return _inputs_current(self, "Dependencies", tuple(self.sources.items()))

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
    with FRAME.set(FRAME.get()._replace(collector=dependencies)):
        yield dependencies


@contextmanager
def observe_reads() -> Generator[Dependencies]:
    """Collect dependencies of a read-only computation."""
    dependencies = Dependencies()
    with FRAME.set(FRAME.get()._replace(read_only=object(), collector=dependencies)):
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
