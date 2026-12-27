"""Track the component lifetimes behind planned interactions."""

from collections.abc import Callable, Iterator, Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING

from squid_ui.errors import LayoutInvariantError
from squid_ui.layout import ElementRef

if TYPE_CHECKING:
    from squid_ui._context import Plugins
    from squid_ui.runtime.definition import AnyComponent


def placement_depth(path: str) -> int:
    return 0 if path == "$" else path.count(".") + 1


def ancestors(path: str) -> Iterator[str]:
    """Yield the parent placement through the root, whose children have no prefix."""
    while path != "$":
        path = path.rpartition(".")[0] or "$"
        yield path


class PlacementScope:
    """Identify a component placement even when another instance later uses its path."""

    def __init__(self, path: str, placements: PlacementScopes, plugins: Plugins | None) -> None:
        self.path = path
        self.placements = placements
        self.plugins = plugins
        self.active = True

    def lineage(self, scopes: Mapping[str, PlacementScope]) -> Iterator[PlacementScope]:
        """Visit this placement and its ancestors in one render, nearest first."""
        yield self
        for path in ancestors(self.path):
            yield scopes[path]

    def reveal(self, reference: ElementRef[object], sequence: int) -> None:
        if not self.active or self.placements.on_reveal is None:
            message = "this placement cannot request navigation"
            raise LayoutInvariantError(message)
        self.placements.on_reveal(self, reference, sequence)


class PlacementScopes:
    """Bind actions to candidate placements and retire scopes removed by delivery."""

    def __init__(self) -> None:
        self.on_reveal: Callable[[PlacementScope, ElementRef[object], int], None] | None = None
        self._scopes: dict[tuple[AnyComponent, str], PlacementScope] = {}
        self.selected: Mapping[str, PlacementScope] = MappingProxyType({})

    def select(self, components: Mapping[str, AnyComponent]) -> None:
        selected = {}
        for path, owner in components.items():
            key = (owner, path)
            scope = self._scopes.get(key)
            if scope is None:
                scope = self._scopes[key] = PlacementScope(path, self, owner._plugins)
            selected[path] = scope
        if self.selected != selected:
            self.selected = MappingProxyType(selected)

    def retain(self, components: Mapping[str, AnyComponent]) -> None:
        removed = [key for key in self._scopes if components.get(key[1]) is not key[0]]
        for key in removed:
            self._scopes.pop(key).active = False
        self.select(components)
