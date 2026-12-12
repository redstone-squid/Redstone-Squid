"""Track component placements for scoped interaction navigation."""

from collections.abc import Awaitable, Callable, Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar

from squid_reactivity import Reactive
from squid_ui.errors import LayoutInvariantError
from squid_ui.layout import ElementRef

_CURRENT: ContextVar[PlacementScope | None] = ContextVar("squid_ui_placement", default=None)


class PlacementScope:
    """Identify a component placement even when another instance later uses its path."""

    def __init__(self, path: str, placements: PlacementScopes) -> None:
        self.path = path
        self.placements = placements
        self.active = True

    @contextmanager
    def activate(self) -> Generator[None]:
        if not self.active:
            msg = "interaction placement is no longer mounted"
            raise LayoutInvariantError(msg)
        with _CURRENT.set(self):
            yield

    def reveal(self, reference: ElementRef[object], sequence: int) -> None:
        if not self.active or self.placements.on_reveal is None:
            message = "this placement cannot request navigation"
            raise LayoutInvariantError(message)
        self.placements.on_reveal(self, reference, sequence)

    def bind[EventT](self, callback: Callable[[EventT], Awaitable[None]]) -> Callable[[EventT], Awaitable[None]]:
        """Retain the originating placement for an ad hoc form's later callback."""

        async def invoke(event: EventT) -> None:
            with self.activate():
                await callback(event)

        return invoke


class PlacementScopes:
    """Bind actions to candidate placements and retire scopes removed by delivery."""

    def __init__(self) -> None:
        self.on_reveal: Callable[[PlacementScope, ElementRef[object], int], None] | None = None
        self.scopes: dict[tuple[Reactive, str], PlacementScope] = {}
        self._selected: dict[str, PlacementScope] = {}

    def for_key(self, key: str) -> PlacementScope | None:
        """Find the nearest enclosing placement, allowing dots in a local control key."""
        path, _, _ = key.rpartition(".")
        while path:
            if scope := self._selected.get(path):
                return scope
            path, _, _ = path.rpartition(".")
        return self._selected.get("$")

    def select(self, components: Mapping[str, Reactive]) -> None:
        selected = {}
        for path, owner in components.items():
            key = (owner, path)
            scope = self.scopes.get(key)
            if scope is None:
                scope = self.scopes[key] = PlacementScope(path, self)
            selected[path] = scope
        self._selected = selected

    def retain(self, components: Mapping[str, Reactive]) -> None:
        removed = [key for key in self.scopes if components.get(key[1]) is not key[0]]
        for key in removed:
            self.scopes.pop(key).active = False
        self.select(components)


def placement_scope() -> PlacementScope | None:
    return _CURRENT.get()
