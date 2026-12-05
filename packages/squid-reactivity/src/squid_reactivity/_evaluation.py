"""Detect cycles across computed values, resource loads, and operations."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from squid_reactivity._errors import ReactiveCycleError

_EVALUATION_STACK: ContextVar[tuple[tuple[object, str], ...]] = ContextVar("squid_reactivity_settling", default=())
"""The derived nodes currently producing a value on this task with their labels, outermost first.

Task-local rather than global: two independent values settled concurrently each copy the
context, so one cannot be mistaken for the other's dependency. A computed and a resource share
one stack because a chain can run through both, and a cycle should be named whole.
"""


def cycle_path(node: object) -> tuple[str, ...] | None:
    """Return the cycle ending at ``node``, or None if it is not already active.

    The path starts at the first occurrence of the node and repeats it at the
    end. Callers that led into the cycle are excluded from the diagnostic.
    """
    stack = _EVALUATION_STACK.get()
    for index, (entered, _) in enumerate(stack):
        if entered is node:
            labels = tuple(label for _, label in stack[index:])
            return (*labels, labels[0])
    return None


@contextmanager
def settling(node: object, label: str) -> Iterator[None]:
    """Track a computation or load, raising before it re-enters an active dependency."""
    path = cycle_path(node)
    if path is not None:
        raise ReactiveCycleError(path)
    with _EVALUATION_STACK.set((*_EVALUATION_STACK.get(), (node, label))):
        yield
