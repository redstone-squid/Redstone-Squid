"""Task-local scopes for capturing reads, enforcing write rules and detecting cycles."""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import TYPE_CHECKING, NamedTuple, Protocol

from squid_reactivity._errors import ReactiveCycleError

if TYPE_CHECKING:
    from squid_reactivity._tracking import Dependencies, _ReactiveSource


class AsyncBinding[StatusT](Protocol):
    """An observed asynchronous value whose loader runs in the caller's task."""

    __slots__ = ()

    @property
    def pending(self) -> bool: ...

    async def resolve(self) -> StatusT:
        """Start or join work and return its status instead of unwrapping its value."""
        ...


class EvaluationFrame(NamedTuple):
    collector: Dependencies | None = None
    loading: object | None = None
    bindings: list[AsyncBinding[object]] | None = None
    stack: tuple[object, ...] = ()
    read_only: object | None = None

    def record(self, source: _ReactiveSource, version: int) -> None:
        # A load reading its own status would invalidate itself on installation.
        if self.collector is not None and self.loading is not source:
            self.collector.record(source, version)


_EMPTY = EvaluationFrame()
FRAME = ContextVar("squid_reactivity_evaluation", default=_EMPTY)


def cycle_path(node: object) -> tuple[str, ...] | None:
    """Return the cycle ending at ``node``, or None if it is not already active.

    The path starts at the first occurrence of the node and repeats it at the
    end. Callers that led into the cycle are excluded from the diagnostic.
    """
    stack = FRAME.get().stack
    for index, entered in enumerate(stack):
        if entered is node:
            return (*(str(held) for held in stack[index:]), str(node))
    return None


def entering(node: object) -> tuple[object, ...]:
    """Extend the active stack, reporting a cycle before re-entry."""
    if path := cycle_path(node):
        raise ReactiveCycleError(path)
    return (*FRAME.get().stack, node)


@contextmanager
def settling(node: object) -> Generator[None]:
    """Track a computation or load, raising before it re-enters an active dependency.

    Cycle messages name each node with ``str()``.
    """
    with FRAME.set(FRAME.get()._replace(stack=entering(node))):
        yield


def collecting(
    inputs: Dependencies, *, loading: object | None = None, readonly: bool = False
) -> Token[EvaluationFrame]:
    frame = FRAME.get()
    return FRAME.set(
        frame._replace(collector=inputs, loading=loading, read_only=object() if readonly else frame.read_only)
    )


def computing(node: object, inputs: Dependencies) -> Token[EvaluationFrame]:
    return FRAME.set(EvaluationFrame(inputs, None, FRAME.get().bindings, entering(node), object()))


def delivering() -> Token[EvaluationFrame]:
    """Run listeners outside the caller's dependency capture and write restrictions."""
    return FRAME.set(FRAME.get()._replace(collector=None, loading=None, read_only=None))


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


def _observe(binding: AsyncBinding[object]) -> None:
    # Reuse would skip discovery in the next async-observation scope.
    observed = FRAME.get().bindings
    if observed is not None:
        observed.append(binding)
