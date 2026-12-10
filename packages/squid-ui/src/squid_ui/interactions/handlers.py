"""Explicit frontend implementations selected when a control is bound."""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Self, cast, override

from squid_ui._placements import PlacementScope, PlacementScopes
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

    def __init__(self, frontend: str, placements: PlacementScopes | None = None) -> None:
        self.frontend = frontend
        self.placements = placements
        self._visited: dict[int, object] = {}
        self._scoped_specs: dict[tuple[int, int], FormSpec[Any]] = {}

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

    def _mapping[ValueT](self, values: Mapping[str, ValueT], bind: Callable[[ValueT], ValueT]) -> Mapping[str, ValueT]:
        def resolve() -> Mapping[str, ValueT]:
            mapped = {key: bind(value) for key, value in values.items()}
            return mapped if any(mapped[key] is not value for key, value in values.items()) else values

        return self.cached(values, resolve)

    def actions[EventT: ActionEvent[Any]](
        self, bindings: Mapping[str, ActionBinding[EventT]]
    ) -> Mapping[str, ActionBinding[EventT]]:
        return self._mapping(bindings, self.action)

    def action[EventT: ActionEvent[Any]](self, binding: ActionBinding[EventT]) -> ActionBinding[EventT]:
        def resolve() -> ActionBinding[EventT]:
            handler = self.callback(binding.handler)
            if (
                self.placements is not None
                and not binding.routes
                and (scope := self.placements.for_key(binding.key)) is not None
                and not isinstance(handler, _ScopedHandler)
            ):
                handler = _ScopedHandler(handler, scope)
            routes = self.actions(binding.routes)
            return (
                replace(binding, handler=handler, routes=routes)
                if handler is not binding.handler or routes is not binding.routes
                else binding
            )

        return self.cached(binding, resolve)

    def form_spec[ContextT](self, spec: FormSpec[ContextT], key: str) -> FormSpec[ContextT]:
        """Bind a spec's callbacks and run them in the placement scope of the form's ``key``.

        The trigger that presents a form and the form's binding resolve to the same spec,
        so a frontend can recognize the form it prepared for that key.
        """

        def resolve() -> FormSpec[ContextT]:
            submit = None if spec.on_submit is None else self.callback(spec.on_submit)
            invalid = None if spec.on_invalid is None else self.callback(spec.on_invalid)
            if submit is spec.on_submit and invalid is spec.on_invalid:
                return spec
            return replace(spec, on_submit=submit, on_invalid=invalid)

        bound = self.cached(spec, resolve)
        if self.placements is None or (scope := self.placements.for_key(key)) is None:
            return bound
        identity = (id(bound), id(scope))
        if (scoped := self._scoped_specs.get(identity)) is None:
            submit = bound.on_submit
            if submit is not None and (not isinstance(submit, _ScopedHandler) or submit.scope is not scope):
                submit = _ScopedHandler(submit, scope)
            invalid = None if bound.on_invalid is None else _ScopedHandler(bound.on_invalid, scope)
            scoped = self._scoped_specs[identity] = replace(bound, on_submit=submit, on_invalid=invalid)
        # Each entry is stored from the spec it is keyed by.
        return cast("FormSpec[ContextT]", scoped)

    def form[ContextT](self, binding: FormBinding[ContextT]) -> FormBinding[ContextT]:
        def resolve() -> FormBinding[ContextT]:
            spec = self.form_spec(binding.spec, binding.key)
            return replace(binding, spec=spec) if spec is not binding.spec else binding

        return self.cached(binding, resolve)

    def forms[ContextT](self, bindings: Mapping[str, FormBinding[ContextT]]) -> Mapping[str, FormBinding[ContextT]]:
        return self._mapping(bindings, self.form)


def bind_handlers(
    actions: Mapping[str, ActionBinding],
    forms: Mapping[str, FormBinding],
    frontend: str,
    placements: PlacementScopes | None = None,
) -> tuple[Mapping[str, ActionBinding], Mapping[str, FormBinding]]:
    """Resolve frontend registrations along framework-declared callback edges.

    Application callback objects and their data remain opaque. Generated adapters
    explicitly declare their children rather than exposing every dataclass field.
    """
    binder = _HandlerBinder(frontend, placements)
    return binder.actions(actions), binder.forms(forms)
