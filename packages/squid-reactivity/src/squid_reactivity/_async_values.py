"""Discover asynchronous values and share one execution among multiple waiters.

Bindings expose pending status and a resolve operation. Observation collects bindings
accessed within a scope without starting them. Execution coordinates callers that
share the result of one load.
"""

from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Protocol

from squid_reactivity._read_capture import unsupported_read
from squid_reactivity.completion import Completion


class AsyncBinding[StatusT](Protocol):
    """An observed asynchronous value whose loader runs in the caller's task."""

    __slots__ = ()

    @property
    def pending(self) -> bool: ...

    async def resolve(self) -> StatusT:
        """Start or join work and return its status instead of unwrapping its value."""
        ...


_ASYNC_BINDING_COLLECTOR: ContextVar[list[AsyncBinding[object]] | None] = ContextVar(
    "squid_reactivity_observed_async_bindings", default=None
)
"""Bindings accessed in an observation scope, separate from versioned dependencies.

The observation scope owns the list. Nested scopes replace it and restore the outer list;
child tasks inherit that same list. Collection discovers work but never starts loaders.
"""


@contextmanager
def observe_async_bindings() -> Generator[list[AsyncBinding[object]]]:
    """Collect asynchronous bindings accessed inside this scope without starting them.

    A caller can resolve pending bindings after a synchronous computation finishes,
    then run the computation again with its asynchronous inputs available.
    """
    observed: list[AsyncBinding[object]] = []
    token = _ASYNC_BINDING_COLLECTOR.set(observed)
    try:
        yield observed
    finally:
        _ASYNC_BINDING_COLLECTOR.reset(token)


def unique_async_bindings(bindings: list[AsyncBinding[object]]) -> tuple[AsyncBinding[object], ...]:
    """Remove repeated bindings by identity, preserving first-access order."""
    seen: set[int] = set()
    unique: list[AsyncBinding[object]] = []
    for binding in bindings:
        identity = id(binding)
        if identity not in seen:
            seen.add(identity)
            unique.append(binding)
    return tuple(unique)


def _observe(binding: AsyncBinding[object]) -> None:
    # Reuse would skip discovery in the next async-observation scope.
    unsupported_read()
    observed = _ASYNC_BINDING_COLLECTOR.get()
    if observed is not None:
        observed.append(binding)


class _Execution[StatusT]:
    """Run once in the first caller's task; other callers join its completion.

    The owner supplies the final status even when loading is interrupted. It may
    cancel completion explicitly when cancellation is a terminal outcome.
    Observers can wait before an owner calls run; waiting never starts work.
    """

    def __init__(self) -> None:
        self.completion: Completion[StatusT] = Completion()
        self._started = False

    @property
    def done(self) -> bool:
        """Whether execution and its cleanup have finished."""
        return self.completion.done

    async def wait(self) -> StatusT:
        """Observe completion without starting work or owning its cancellation."""
        return await self.completion.wait()

    async def run(self, loader: Callable[[], Awaitable[StatusT]], status: Callable[[], StatusT]) -> StatusT:
        if self._started:
            if not self.done:
                await self.wait()
            return status()
        self._started = True
        try:
            return await loader()
        finally:
            self.completion.resolve(status())
