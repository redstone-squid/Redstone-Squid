"""Discover the asynchronous values a synchronous computation read.

Bindings expose pending status and a resolve operation. Observation collects bindings
accessed within a scope without starting them.
"""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Protocol

from squid_reactivity._frame import FRAME
from squid_reactivity._read_capture import unsupported_read


class AsyncBinding[StatusT](Protocol):
    """An observed asynchronous value whose loader runs in the caller's task."""

    __slots__ = ()

    @property
    def pending(self) -> bool: ...

    async def resolve(self) -> StatusT:
        """Start or join work and return its status instead of unwrapping its value."""
        ...


@contextmanager
def observe_async_bindings() -> Generator[list[AsyncBinding[object]]]:
    """Collect asynchronous bindings accessed inside this scope without starting them.

    A caller can resolve pending bindings after a synchronous computation finishes,
    then run the computation again with its asynchronous inputs available.
    """
    observed: list[AsyncBinding[object]] = []
    token = FRAME.set(FRAME.get()._replace(bindings=observed))
    try:
        yield observed
    finally:
        FRAME.reset(token)


def _observe(binding: AsyncBinding[object]) -> None:
    # Reuse would skip discovery in the next async-observation scope.
    unsupported_read()
    observed = FRAME.get().bindings
    if observed is not None:
        observed.append(binding)
