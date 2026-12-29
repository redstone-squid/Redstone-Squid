"""Bind one component placement to actions and the forms they open."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from squid_reactivity.transactions import Transaction
from squid_ui._context import Plugins, lookup
from squid_ui._placements import PlacementScope
from squid_ui.context_keys import ExtensionPoint
from squid_ui.errors import LayoutInvariantError
from squid_ui.interactions import ActionEvent, ActionMode
from squid_ui.interactions.forms import FormLike, FormSpec, SubmitHandler
from squid_ui.layout import navigation_sequence
from squid_ui.paths import ComponentPath
from squid_ui.refs import Pointer


@dataclass(slots=True)
class Invocation:
    """Shared by every recast of one event. Cleared when its handler exits."""

    scope: InteractionScope | None


@dataclass(frozen=True, slots=True)
class InteractionScope:
    """A control's placement and the installations visible when it was bound."""

    placement: PlacementScope
    plugins: tuple[Plugins, ...]

    @classmethod
    def at(cls, path: ComponentPath, scopes: Mapping[ComponentPath, PlacementScope]) -> InteractionScope:
        placement = scopes[path]
        # An ancestor can change while the same child remains mounted at this path.
        plugins = tuple(owner.plugins for owner in placement.lineage(scopes) if owner.plugins is not None)
        return cls(placement, plugins)

    async def invoke[EventT: ActionEvent[Any]](
        self, callback: Callable[[EventT], Awaitable[None]], event: EventT
    ) -> None:
        if not self.placement.active:
            msg = "interaction placement is no longer mounted"
            raise LayoutInvariantError(msg)
        invocation = Invocation(self)
        try:
            await callback(replace(event, _invocation=invocation))
        finally:
            invocation.scope = None

    def use[T](self, source: Callable[[], T] | ExtensionPoint[T]) -> T | tuple[T, ...]:
        return lookup(self.plugins, source)

    def reveal(self, reference: Pointer, transaction: Transaction) -> None:
        if transaction.readonly:
            message = "read-only actions cannot request navigation"
            raise RuntimeError(message)
        sequence = next(navigation_sequence)
        transaction.after_commit(lambda _result: self.placement.reveal(reference, sequence))

    def form[ContextT](
        self,
        form: FormLike[ContextT],
        *,
        on_submit: SubmitHandler[ContextT] | None = None,
        mode: ActionMode | None = None,
    ) -> FormSpec[ContextT]:
        """Retain this binding for a later submission, including invalid attempts."""
        spec = FormSpec.of(form, on_submit=on_submit, mode=mode)
        submit, invalid = spec.on_submit, spec.on_invalid
        if submit is not None and not isinstance(submit, ScopedHandler):
            submit = ScopedHandler(submit, self)
        if invalid is not None and not isinstance(invalid, ScopedHandler):
            invalid = ScopedHandler(invalid, self)
        if submit is spec.on_submit and invalid is spec.on_invalid:
            return spec
        return replace(spec, on_submit=submit, on_invalid=invalid)


@dataclass(frozen=True, slots=True)
class ScopedHandler[EventT: ActionEvent[Any]]:
    callback: Callable[[EventT], Awaitable[None]]
    scope: InteractionScope

    async def __call__(self, event: EventT) -> None:
        await self.scope.invoke(self.callback, event)
