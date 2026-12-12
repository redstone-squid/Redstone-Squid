"""Task-local scopes inherited by nested reactive evaluations."""

from contextvars import ContextVar
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from squid_reactivity._async_values import AsyncBinding
    from squid_reactivity._tracking import _DependencyCollector


class EvaluationFrame(NamedTuple):
    collector: _DependencyCollector | None = None
    bindings: list[AsyncBinding[object]] | None = None
    stack: tuple[object, ...] = ()
    read_only: object | None = None


_EMPTY = EvaluationFrame()
FRAME = ContextVar("squid_reactivity_evaluation", default=_EMPTY)
