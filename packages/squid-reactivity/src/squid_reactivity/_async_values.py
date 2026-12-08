"""Discover the asynchronous values a synchronous computation read.

Bindings expose pending status and a resolve operation. Observation collects bindings
accessed within a scope without starting them.
"""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Protocol

from squid_reactivity._read_capture import unsupported_read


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


def _observe(binding: AsyncBinding[object]) -> None:
    # Reuse would skip discovery in the next async-observation scope.
    unsupported_read()
    observed = _ASYNC_BINDING_COLLECTOR.get()
    if observed is not None:
        observed.append(binding)
