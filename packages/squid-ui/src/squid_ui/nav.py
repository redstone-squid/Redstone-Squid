"""Render navigation controls or read the nearest collection navigator."""

from typing import Protocol

from squid_ui.context_keys import ContextKey
from squid_ui.planning.pagination.navigation import (
    NavFactory,
)
from squid_ui.planning.pagination.navigation import (
    NavigationContext as Controls,
)
from squid_ui.planning.pagination.navigation import (
    auto_nav as auto,
)
from squid_ui.planning.pagination.navigation import (
    default_nav as steps,
)
from squid_ui.planning.pagination.navigation import (
    page_jump_nav as jump,
)
from squid_ui.planning.pagination.navigation import (
    page_select_nav as select,
)


class CollectionNavigation(Protocol):
    """Observe and move through one collection in a reactive transaction."""

    @property
    def page(self) -> int | None: ...

    @property
    def page_size(self) -> int: ...

    @property
    def total_pages(self) -> int | None: ...

    @property
    def busy(self) -> bool: ...

    @property
    def can_next(self) -> bool: ...

    @property
    def can_previous(self) -> bool: ...

    def resize(self, size: int) -> None: ...
    def first(self) -> None: ...
    def last(self) -> None: ...

    def next(self) -> None: ...

    def previous(self) -> None: ...

    def go_to_page(self, page: int, *, size: int | None = None) -> None: ...

    def reveal(self, key: str) -> None: ...

    def refresh(self) -> None: ...


current = ContextKey[CollectionNavigation]("navigator")

factory = ContextKey[NavFactory]("nav_factory")

__all__ = ["CollectionNavigation", "Controls", "auto", "current", "factory", "jump", "select", "steps"]
