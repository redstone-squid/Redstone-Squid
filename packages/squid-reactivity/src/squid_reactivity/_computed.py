"""Declare synchronous and asynchronous derived properties."""

from collections.abc import Callable, Coroutine
from inspect import iscoroutinefunction
from typing import Any, Protocol, overload

from squid_reactivity._core import _Computed
from squid_reactivity._errors import _AtomicResourcePending
from squid_reactivity.resources import Failed, PendingMode, _AtomicResourceDescriptor
from squid_reactivity.transactions._state import ReactiveStateOwner, read_only


class _AsyncComputed:
    def __init__(self, function: Callable[[Any], Coroutine[Any, Any, Any]]) -> None:
        async def load(owner: ReactiveStateOwner) -> Any:
            with read_only():
                return await function(owner)

        load.__name__ = function.__name__
        self.binding = _AtomicResourceDescriptor(load, pending_mode=PendingMode.ATOMIC)

    def __set_name__(self, owner: type, name: str) -> None:
        self.binding.__set_name__(owner, name)

    def __get__(self, instance: ReactiveStateOwner | None, owner: type | None = None) -> Any:
        if instance is None:
            return self
        bound = self.binding.__get__(instance, owner)
        # Suspend the entire derivation so a new input cannot be paired with an old result.
        if bound.pending:
            raise _AtomicResourcePending(bound)
        status = bound.status
        if isinstance(status, Failed):
            raise status.error
        return status.value


class _ComputedDecorator(Protocol):
    @overload
    def __call__[T](self, function: Callable[[Any], Coroutine[Any, Any, T]], /) -> T: ...

    @overload
    def __call__[T](self, function: Callable[[Any], T], /) -> T: ...


@overload
def computed[T](function: Callable[[Any], Coroutine[Any, Any, T]], *, reuse: bool = False) -> T: ...


@overload
def computed[T](function: Callable[[Any], T], *, reuse: bool = False) -> T: ...


@overload
def computed(function: None = None, *, reuse: bool = False) -> _ComputedDecorator: ...


def computed(function: Callable[[Any], Any] | None = None, *, reuse: bool = False) -> Any:
    """Cache a read-only derivation and track the reactive inputs it reads.

    An async def exposes its resolved value. Rendering waits for pending inputs
    and retries the derivation. A failed read raises the loader's exception.
    Async bodies may run again when a dependency needs loading.

    Synchronous results are cached per transaction and read policy. Use
    reuse=True for expensive synchronous derivations that can safely replay
    their input observations across transactions.
    """

    def decorate(body: Callable[[Any], Any]) -> Any:
        if iscoroutinefunction(body):
            if reuse:
                message = "reuse=True requires a synchronous computed"
                raise TypeError(message)
            return _AsyncComputed(body)
        return _Computed(body, reuse=reuse)

    return decorate if function is None else decorate(function)
