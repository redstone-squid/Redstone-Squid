"""Values shared by the current component placement."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, cast, overload

from squid_ui.context_keys import ContextKey


class RenderContext:
    """One render's writable bindings, then its inline children's read-only view."""

    __slots__ = ("bindings", "writable")

    def __init__(self, bindings: dict[ContextKey[Any], object]) -> None:
        self.bindings: dict[ContextKey[Any], object] | None = bindings
        self.writable = True


_current = ContextVar[RenderContext | None]("squid_ui_render", default=None)


@contextmanager
def render_context(bindings: dict[ContextKey[Any], object]) -> Iterator[RenderContext]:
    frame = RenderContext(bindings)
    with _current.set(frame):
        try:
            yield frame
        finally:
            # A copied Python context must not retain access after this render.
            frame.bindings = None


def rendering() -> bool:
    frame = _current.get()
    return frame is not None and frame.bindings is not None


class _Missing:
    __slots__ = ()


_MISSING = _Missing()


@overload
def use[T](source: ContextKey[T]) -> T: ...


@overload
def use[T](source: ContextKey[T], *, default: T) -> T: ...


def use[T](source: ContextKey[T], *, default: T | _Missing = _MISSING) -> T:
    """Read the nearest binding during render. Capture it here for later actions."""
    frame = _current.get()
    if frame is None or frame.bindings is None:
        msg = "use() requires an active render"
        raise RuntimeError(msg)
    if source in frame.bindings:
        return cast(T, frame.bindings[source])
    if not isinstance(default, _Missing):
        return default
    msg = f"no value was provided for context key {source.name!r}"
    raise LookupError(msg)


def provide[T](key: ContextKey[T], value: T) -> None:
    """Share a borrowed value with descendants for this render."""
    frame = _current.get()
    if frame is None or frame.bindings is None or not frame.writable:
        msg = "provide() requires a stateful component's render"
        raise RuntimeError(msg)
    if not isinstance(key, ContextKey):
        msg = "provide() requires a ContextKey"
        raise TypeError(msg)
    frame.bindings[key] = value
