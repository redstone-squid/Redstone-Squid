"""Explicit frontend implementations selected when a control is bound."""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Self, cast, override

from squid_ui._placements import PlacementScope
from squid_ui.interactions import ActionBinding, ActionEvent

if TYPE_CHECKING:
    from squid_ui.interactions.forms import FormBinding, FormSpec


@dataclass(frozen=True, slots=True)
class FrontendHandler[EventT: ActionEvent[Any] = ActionEvent]:
    """One explicitly registered frontend implementation."""

    frontend: str
    callback: Callable[[EventT], Awaitable[None]]

    async def __call__(self, event: EventT) -> None:
        if event.metadata.get("frontend") != self.frontend:
            message = f"handler requires the {self.frontend!r} frontend"
            raise TypeError(message)
        await self.callback(event)


@dataclass(frozen=True, slots=True)
class HandlerSet[EventT: ActionEvent[Any] = ActionEvent]:
    """Frontend implementations with an optional portable fallback."""

    branches: tuple[FrontendHandler[EventT], ...]
    fallback: Callable[[EventT], Awaitable[None]] | None = None

    def __post_init__(self) -> None:
        names = [branch.frontend for branch in self.branches]
        if len(names) != len(set(names)):
            message = "a handler set cannot repeat a frontend"
            raise ValueError(message)
        if not names and self.fallback is None:
            message = "a handler set needs an implementation"
            raise ValueError(message)

    def select(self, frontend: str) -> Callable[[EventT], Awaitable[None]]:
        for branch in self.branches:
            if branch.frontend == frontend:
                return branch
        if self.fallback is not None:
            return self.fallback
        message = f"no handler implementation for frontend {frontend!r}"
        raise TypeError(message)

    async def __call__(self, event: EventT) -> None:
        await self.select(event.metadata["frontend"])(event)


def handlers[EventT: ActionEvent[Any]](
    *branches: FrontendHandler[EventT],
    fallback: Callable[[EventT], Awaitable[None]] | None = None,
) -> HandlerSet[EventT]:
    """Choose the frontend's implementation, then the portable fallback."""
    return HandlerSet(branches, fallback)


class _HandlerComposition(ABC):
    """Framework-owned callback edges that participate in frontend selection.

    Implementations bind only declared callback children. Application values held
    beside those children are opaque, even when they happen to be dataclasses.
    """

    @abstractmethod
    def _bind_handlers(self, binder: _HandlerBinder) -> Self: ...


@dataclass(frozen=True, slots=True)
class _ScopedHandler[EventT: ActionEvent[Any]](_HandlerComposition):
    callback: Callable[[EventT], Awaitable[None]]
    scope: PlacementScope

    async def __call__(self, event: EventT) -> None:
        with self.scope.activate():
            await self.callback(event)

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        callback = binder.callback(self.callback)
        return replace(self, callback=callback) if callback is not self.callback else self


class _HandlerBinder:
    """Select one frontend across a plan's explicit callback graph.

    Unchanged objects retain identity. A shared child is resolved once across both
    action and form bindings; backreferences retain the original object as before.
    """

    def __init__(self, frontend: str, scope: PlacementScope | None = None) -> None:
        self.frontend = frontend
        self.scope = scope
        self._visited: dict[int, object] = {}

    def cached[T](self, source: T, resolve: Callable[[], T]) -> T:
        """Preserve sharing for one explicitly declared framework value."""
        identity = id(source)
        if identity in self._visited:
            # Each entry is resolved by the same typed operation that first saw it.
            return cast(T, self._visited[identity])
        self._visited[identity] = source
        result = resolve()
        self._visited[identity] = result
        return result

    def callback[EventT](self, callback: Callable[[EventT], Awaitable[None]]) -> Callable[[EventT], Awaitable[None]]:
        def resolve() -> Callable[[EventT], Awaitable[None]]:
            if isinstance(callback, HandlerSet):
                return callback.select(self.frontend)
            if isinstance(callback, FrontendHandler):
                if callback.frontend != self.frontend:
                    message = f"handler for {callback.frontend!r} cannot be bound on {self.frontend!r}"
                    raise TypeError(message)
                return callback
            if isinstance(callback, _HandlerComposition):
                # Self preserves the callable type; narrowing loses that intersection.
                return cast(Callable[[EventT], Awaitable[None]], callback._bind_handlers(self))
            return callback

        return self.cached(callback, resolve)

    def composition[T](self, value: T) -> T:
        """Bind framework-owned callbacks of any signature, preserving application callbacks."""
        if isinstance(value, _HandlerComposition):
            return self.cached(value, lambda: value._bind_handlers(self))
        return value

    def actions[EventT: ActionEvent[Any]](
        self, bindings: Mapping[str, ActionBinding[EventT]]
    ) -> Mapping[str, ActionBinding[EventT]]:
        return self.cached(bindings, lambda: _map_bindings(bindings, lambda _, route: self.action(route)))

    def action[EventT: ActionEvent[Any]](self, binding: ActionBinding[EventT]) -> ActionBinding[EventT]:
        def resolve() -> ActionBinding[EventT]:
            handler = self.callback(binding.handler)
            if self.scope is not None and not binding.routes:
                handler = _ScopedHandler(handler, self.scope)
            routes = self.actions(binding.routes)
            return (
                replace(binding, handler=handler, routes=routes)
                if handler is not binding.handler or routes is not binding.routes
                else binding
            )

        return self.cached(binding, resolve)

    def form_spec[ContextT](self, spec: FormSpec[ContextT]) -> FormSpec[ContextT]:
        """The trigger and its form binding must share one prepared spec per placement."""

        def resolve() -> FormSpec[ContextT]:
            submit = None if spec.on_submit is None else self.callback(spec.on_submit)
            invalid = None if spec.on_invalid is None else self.callback(spec.on_invalid)
            if self.scope is not None:
                if submit is not None:
                    submit = _ScopedHandler(submit, self.scope)
                if invalid is not None:
                    invalid = _ScopedHandler(invalid, self.scope)
            if submit is spec.on_submit and invalid is spec.on_invalid:
                return spec
            return replace(spec, on_submit=submit, on_invalid=invalid)

        return self.cached(spec, resolve)

    def form[ContextT](self, binding: FormBinding[ContextT]) -> FormBinding[ContextT]:
        def resolve() -> FormBinding[ContextT]:
            spec = self.form_spec(binding.spec)
            return replace(binding, spec=spec) if spec is not binding.spec else binding

        return self.cached(binding, resolve)


def _map_bindings[T](bindings: Mapping[str, T], bind: Callable[[str, T], T]) -> Mapping[str, T]:
    mapped = {key: bind(key, value) for key, value in bindings.items()}
    return mapped if any(mapped[key] is not value for key, value in bindings.items()) else bindings


def bind_handlers(
    actions: Mapping[str, ActionBinding],
    forms: Mapping[str, FormBinding],
    frontend: str,
    scopes: Mapping[str, PlacementScope] | None = None,
    owners: Mapping[str, str] | None = None,
) -> tuple[Mapping[str, ActionBinding], Mapping[str, FormBinding]]:
    """Bind each control and all of its routes in the authoring placement.

    Sharing is local to a placement. In particular, two placements can present
    the same form spec with different submission callbacks.
    """
    binders: dict[str, _HandlerBinder] = {}

    def binder(key: str) -> _HandlerBinder:
        path = owners[key] if owners else "$"
        if path not in binders:
            binders[path] = _HandlerBinder(frontend, scopes.get(path) if scopes else None)
        return binders[path]

    return (
        _map_bindings(actions, lambda key, action: binder(key).action(action)),
        _map_bindings(forms, lambda key, form: binder(key).form(form)),
    )
