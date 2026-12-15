"""Resolve shared values for plugin installation, rendering and interactions."""

import inspect
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, cast, overload

from squid_ui.context_keys import ContextKey

type Factory = Callable[[], object]


def _name(factory: Factory) -> str:
    return getattr(factory, "__qualname__", type(factory).__qualname__)


class Plugins:
    """One installation. Keep factories alive and compare them by identity, even for callable objects."""

    def __init__(self, factories: tuple[Factory, ...]) -> None:
        self._factories: dict[int, Factory] = {}
        self.exports: dict[int, object] = {}
        self.path: list[int] = []
        for factory in factories:
            if not callable(factory) or inspect.iscoroutinefunction(factory) or inspect.isasyncgenfunction(factory):
                msg = f"expected a synchronous plugin factory, got {_name(factory)}"
                raise TypeError(msg)
            if id(factory) in self._factories:
                msg = f"duplicate plugin: {_name(factory)}"
                raise ValueError(msg)
            self._factories[id(factory)] = factory

        with _current.set(self):
            for factory in self._factories.values():
                self.resolve(factory)

    def resolve(self, factory: Factory) -> object:
        key = id(factory)
        if key in self.exports:
            return self.exports[key]
        if key in self.path or key not in self._factories:
            chain = " -> ".join(_name(self._factories[k]) for k in self.path) + f" -> {_name(factory)}"
            if key in self.path:
                msg = f"plugin dependency cycle: {chain}"
                raise ValueError(msg)
            msg = f"missing plugin: {chain}"
            raise LookupError(msg)
        self.path.append(key)
        try:
            value = factory()
            if inspect.isawaitable(value) or inspect.isasyncgen(value):
                if inspect.iscoroutine(value):
                    value.close()
                msg = f"{_name(factory)} must construct a plugin synchronously"
                raise TypeError(msg)
            self.exports[key] = value
            return value
        finally:
            self.path.pop()


# A fresh tuple of the same installations is safe to reuse in the render cache.
_installed = ContextKey[tuple[Plugins, ...]]("plugins", cache_version=lambda stack: stack)


class RenderContext:
    """One render's writable bindings, then its inline children's read-only view."""

    __slots__ = ("bindings", "writable")

    def __init__(self, bindings: dict[ContextKey[Any], object]) -> None:
        self.bindings: dict[ContextKey[Any], object] | None = bindings
        self.writable = True


_current = ContextVar[RenderContext | Plugins | None]("squid_ui_context", default=None)


@contextmanager
def render_context(bindings: dict[ContextKey[Any], object], plugins: Plugins | None = None) -> Generator[RenderContext]:
    if plugins is not None:
        inherited = cast(tuple[Plugins, ...], bindings.get(_installed, ()))
        bindings[_installed] = (plugins, *inherited)
    frame = RenderContext(bindings)
    with _current.set(frame):
        try:
            yield frame
        finally:
            # A copied Python context must not retain access after this render.
            frame.bindings = None


def rendering() -> bool:
    frame = _current.get()
    return isinstance(frame, RenderContext) and frame.bindings is not None


class _Missing:
    __slots__ = ()


_MISSING = _Missing()


@overload
def use[T](source: ContextKey[T] | Callable[[], T]) -> T: ...


@overload
def use[T](source: ContextKey[T], *, default: T) -> T: ...


def use[T](source: ContextKey[T] | Callable[[], T], *, default: T | _Missing = _MISSING) -> T:
    """Read the nearest binding in render, or a local dependency in a plugin factory.

    Capture ordinary context values for later actions. Installed plugins are
    also available to handlers through event.use().
    """
    frame = _current.get()
    if not isinstance(source, ContextKey) and default is not _MISSING:
        msg = "only context keys accept a default"
        raise TypeError(msg)
    if isinstance(frame, Plugins) and frame.path:
        if isinstance(source, ContextKey):
            msg = f"context key {source.name!r} is unavailable during plugin construction"
            raise RuntimeError(msg)
        return cast(T, frame.resolve(source))
    if not isinstance(frame, RenderContext) or frame.bindings is None:
        msg = "use() requires an active render or plugin factory"
        raise RuntimeError(msg)
    if isinstance(source, ContextKey):
        if source in frame.bindings:
            return cast(T, frame.bindings[source])
        if not isinstance(default, _Missing):
            return default
        msg = f"no value was provided for context key {source.name!r}"
        raise LookupError(msg)
    return lookup_plugin(cast(tuple[Plugins, ...], frame.bindings.get(_installed, ())), source)


def lookup_plugin[T](installed: tuple[Plugins, ...], source: Callable[[], T]) -> T:
    """Resolve the nearest installation without creating a new plugin."""
    if isinstance(source, ContextKey):
        msg = "event.use() accepts installed plugins only. Read context keys with ui.use() during render."
        raise TypeError(msg)
    for plugins in installed:
        if id(source) in plugins.exports:
            return cast(T, plugins.exports[id(source)])
    msg = f"no plugin installed for {_name(source)}"
    raise LookupError(msg)


def provide[T](key: ContextKey[T], value: T) -> None:
    """Share a borrowed value with descendants for this render."""
    frame = _current.get()
    if not isinstance(frame, RenderContext) or frame.bindings is None or not frame.writable:
        msg = "provide() requires a stateful component's render"
        raise RuntimeError(msg)
    if not isinstance(key, ContextKey):
        msg = "provide() requires a ContextKey"
        raise TypeError(msg)
    frame.bindings[key] = value
