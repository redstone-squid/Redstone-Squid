"""Native text pagination and ownership of materialized page positions.

Native text may carry a `Paginate` policy. Permission to cut, spill, or replace text
comes from the `truncate`, `spill`, and `best_effort` wrappers and `sl.fallback` instead.
Pagination and semantic lists share PageOwnership, PageEvent, and RoutedPage.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from squid_ui.content.text import TextLike
from squid_ui.interactions import ActionEvent
from squid_ui.interactions.ownership import Controlled, Uncontrolled
from squid_ui.pages import InitialPage

if TYPE_CHECKING:
    from squid_ui.layout import LayoutContext


# --- Who keeps a pager's page ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PageEvent[ContextT = object](ActionEvent[ContextT]):
    """The reader asked a controlled pager to show another page."""

    page: int = 0
    """The requested zero-based page, already clamped to the pages that exist."""


@dataclass(frozen=True, slots=True)
class RoutedPage:
    """An application-owned page whose navigation uses persistent route IDs.

    `route` receives a clamped zero-based target page. `seek_route`, when supplied,
    returns one input route for a jump menu whose submitted value is the target page.
    The host validates input and owns authorization, state persistence, and redraws.

    Planning may call these factories repeatedly, including for discarded candidates.
    They must be safe to repeat; prefer deterministic encoding without registration.
    Only the returned IDs go into the scene, so no Python callback survives delivery.
    """

    value: int
    route: Callable[[int], str]
    seek_route: Callable[[], str] | None = None
    jump_route: Callable[[int, int], str] | None = None
    """Encode a form-opening button from the resolved zero-based page and page count.

    The host opens ``page_jump_form(page, pages)`` and validates its submission
    against current data before seeking. This is separate from the select input route.
    """


type PageOwnership[ContextT = object] = Controlled[int, PageEvent[ContextT]] | Uncontrolled[int] | RoutedPage
"""Who keeps a pager's zero-based page.

A negative page counts from the end, as Python indexing does: `-1` is the last page. The
planner clamps any value to the pages the content actually has, because a pager's page
count is only known after layout. `RoutedPage` supplies an application-owned value
with persistent navigation routes instead of an `on_change` callback.
"""

FIRST_PAGE: PageOwnership = Uncontrolled(0)


def page_owner[ContextT](
    page: int | InitialPage | RoutedPage, on_change: Callable[[PageEvent[ContextT]], Awaitable[None]] | None
) -> PageOwnership[ContextT]:
    """Who keeps a pager's page: the runtime from ``page``, or the application with ``on_change``."""
    if isinstance(page, Uncontrolled | RoutedPage):
        if on_change is not None:
            message = "InitialPage and RoutedPage already say who keeps the page; drop on_change"
            raise TypeError(message)
        return page
    return Uncontrolled(page) if on_change is None else Controlled(page, on_change)


def resolve_page(page: int, extent: int) -> int:
    """Clamp a requested page, counting negative pages from the end, to ``extent`` pages."""
    if page < 0:
        page += extent
    return max(0, min(page, extent - 1))


# --- Native text pagination -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Paginate:
    """Split content into pages with navigation controls and a page footer.

    `boundary` chooses preferred split points; oversized segments are split to fit.
    Supply a stable `key` when planning so this paginator has independent state.

    `page` is where the pager opens, and the runtime remembers page turns. `-1` opens on the
    final page, useful for a traceback or activity log. With `on_change` the application keeps
    the page instead, for example to return to the first page when a filter changes. An
    application-owned pager needs an explicit `key`, and its page is clamped to the pages the
    content has.

    `RoutedPage(value, route, seek_route)` supplies the same page through persistent routes.

    For `Lines`, `per` groups that many entries per page even when space remains.
    Pages that exceed the text budget are split further. `footer` receives the captured
    layout context and replaces this node's default footer.

    `min_fill` is a preferred character count on non-final pages. `widows` is the
    preferred minimum number of fragments on the final page. Both are soft goals:
    fitting within the page budget takes precedence.
    """

    key: str | None = None
    boundary: str = "\n"
    page: int | InitialPage | RoutedPage = 0
    on_change: Callable[[PageEvent], Awaitable[None]] | None = None
    per: int | None = None
    footer: Callable[[LayoutContext], TextLike] | None = None
    min_fill: int = 0
    widows: int = 1

    def __post_init__(self) -> None:
        if isinstance(self.owner, Controlled | RoutedPage) and not self.key:
            message = "an application-owned Paginate needs a key"
            raise ValueError(message)
        if self.per is not None and self.per < 1:
            message = "Paginate(per=...) must be at least 1"
            raise ValueError(message)
        if self.min_fill < 0:
            message = "Paginate(min_fill=...) must not be negative"
            raise ValueError(message)
        if self.widows < 1:
            message = "Paginate(widows=...) must be at least 1"
            raise ValueError(message)

    @property
    def owner(self) -> PageOwnership:
        return page_owner(self.page, self.on_change)


type Overflow = Paginate
