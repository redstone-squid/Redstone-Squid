"""Resolve shared values for plugin installation, rendering and interactions."""

import inspect
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, cast, overload

from squid_ui.context_keys import ContextKey, ExtensionPoint

type Factory = Callable[[], object]


def _name(factory: Factory) -> str:
    return getattr(factory, "__qualname__", type(factory).__qualname__)


class _Contributions(dict[ExtensionPoint[Any], tuple[object, ...]]):
    def add(self, point: object, *values: object) -> None:
        if not isinstance(point, ExtensionPoint):
            msg = "point must be an ExtensionPoint"
            raise TypeError(msg)
        self[point] = (*self.get(point, ()), *values)


class Plugins:
    """A component's declarations. Keep factories alive for identity lookup."""

    def __init__(self) -> None:
        self._factories: tuple[Factory, ...] | None = None
        self._installing = False
        self.exports: dict[int, object] = {}
        self.extensions = _Contributions()

    def contribute[T](self, point: ExtensionPoint[T], value: T) -> None:
        if self._installing:
            msg = "use ui.contribute() in plugin factories"
            raise RuntimeError(msg)
        self.extensions.add(point, value)

    @contextmanager
    def install(self, factories: tuple[Factory, ...]) -> Generator[tuple[object, ...]]:
        if self._installing or self._factories is not None:
            msg = "install all plugins together in one call"
            raise RuntimeError(msg)
        self._installing = True
        try:
            installation = _Installation(factories)
            yield tuple(installation.exports.values())
        finally:
            self._installing = False

        self._factories = factories
        self.exports = installation.exports
        # Resolving a dependency can run a later factory first.
        for key in installation.factories:
            for point, values in installation.contributions[key].items():
                self.extensions.add(point, *values)


class _Installation:
    """Stage exports and contributions until the owner has claimed its services."""

    def __init__(self, factories: tuple[Factory, ...]) -> None:
        self.factories: dict[int, Factory] = {}
        self.exports: dict[int, object] = {}
        self.contributions: dict[int, _Contributions] = {}
        self.path: list[int] = []
        for factory in factories:
            if not callable(factory) or inspect.iscoroutinefunction(factory) or inspect.isasyncgenfunction(factory):
                msg = f"expected a synchronous plugin factory, got {_name(factory)}"
                raise TypeError(msg)
            if id(factory) in self.factories:
                msg = f"duplicate plugin: {_name(factory)}"
                raise ValueError(msg)
            self.factories[id(factory)] = factory

        with _current.set(self):
            for factory in self.factories.values():
                self.resolve(factory)

    def resolve(self, factory: Factory) -> object:
        key = id(factory)
        if key in self.exports:
            return self.exports[key]
        if key in self.path or key not in self.factories:
            chain = " -> ".join(_name(self.factories[k]) for k in self.path) + f" -> {_name(factory)}"
            if key in self.path:
                msg = f"plugin dependency cycle: {chain}"
                raise ValueError(msg)
            msg = f"missing plugin: {chain}"
            raise LookupError(msg)
        self.path.append(key)
        # A caller may have caught a prior failure to construct this dependency.
        self.contributions[key] = _Contributions()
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


_current = ContextVar[RenderContext | _Installation | None]("squid_ui_context", default=None)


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


def contribute[T](point: ExtensionPoint[T], value: T) -> None:
    """Add a value from a plugin factory to its installing component."""
    frame = _current.get()
    if not isinstance(frame, _Installation) or not frame.path:
        msg = "Register contributions inside a plugin factory"
        raise RuntimeError(msg)
    frame.contributions[frame.path[-1]].add(point, value)


class _Missing:
    __slots__ = ()


_MISSING = _Missing()


@overload
def use[T](source: ExtensionPoint[T]) -> tuple[T, ...]: ...


@overload
def use[T](source: ContextKey[T] | Callable[[], T]) -> T: ...


@overload
def use[T](source: ContextKey[T], *, default: T) -> T: ...


def use[T](
    source: ContextKey[T] | Callable[[], T] | ExtensionPoint[T], *, default: T | _Missing = _MISSING
) -> T | tuple[T, ...]:
    """Read a shared value in render, or a local dependency in a plugin factory.

    Extension points collect contributions from the root down to this placement.
    Handlers can read plugins and extension points through event.use().
    """
    frame = _current.get()
    if not isinstance(source, ContextKey) and default is not _MISSING:
        msg = "only context keys accept a default"
        raise TypeError(msg)
    if isinstance(frame, _Installation) and frame.path:
        if isinstance(source, ExtensionPoint):
            msg = f"extension point {source.name!r} is unavailable during plugin construction"
            raise RuntimeError(msg)
        if isinstance(source, ContextKey):
            msg = f"context key {source.name!r} is unavailable during plugin construction"
            raise RuntimeError(msg)
        return cast(T, frame.resolve(source))
    if not isinstance(frame, RenderContext) or frame.bindings is None:
        msg = "Resolve dependencies during rendering or inside a plugin factory"
        raise RuntimeError(msg)
    if isinstance(source, ContextKey):
        if source in frame.bindings:
            return cast(T, frame.bindings[source])
        if not isinstance(default, _Missing):
            return default
        msg = f"no value was provided for context key {source.name!r}"
        raise LookupError(msg)
    return lookup(cast(tuple[Plugins, ...], frame.bindings.get(_installed, ())), source)


def lookup[T](installed: tuple[Plugins, ...], source: Callable[[], T] | ExtensionPoint[T]) -> T | tuple[T, ...]:
    """Collect contributions in tree order or resolve the nearest plugin."""
    if isinstance(source, ExtensionPoint):
        return tuple(cast(T, value) for plugins in reversed(installed) for value in plugins.extensions.get(source, ()))
    if isinstance(source, ContextKey):
        msg = "event.use() accepts plugins and extension points. Read context keys with ui.use() during render."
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
        msg = "Bind context values while rendering a stateful component"
        raise RuntimeError(msg)
    if not isinstance(key, ContextKey):
        msg = "key must be a ContextKey"
        raise TypeError(msg)
    frame.bindings[key] = value
