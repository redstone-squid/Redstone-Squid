"""Detect cycles across computed values, resource loads, and operations."""

from collections.abc import Generator
from contextlib import contextmanager

from squid_reactivity._errors import ReactiveCycleError
from squid_reactivity._frame import FRAME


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


def _equal(left: object, right: object) -> bool:
    """Compare values, treating an equality-check failure as a difference."""
    if left is right:
        return True
    try:
        # Equality on third-party objects can return a non-boolean result.
        return bool(left == right)  # pyrefly: ignore[unnecessary-type-conversion]
    except Exception:
        return False
