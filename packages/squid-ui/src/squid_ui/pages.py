"""Who keeps a pager's page, and positions in already materialized layout pages."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal, Protocol

from squid_reactivity import Reactive, state, transaction
from squid_ui.interactions import ActionEvent
from squid_ui.interactions.ownership import Controlled, Uncontrolled
from squid_ui.layout import ElementRef
from squid_ui.refs import Ref
from squid_ui.routing import RouteRef

if TYPE_CHECKING:
    from squid_ui.planning.pagination.navigation import NavFactory


@dataclass(frozen=True, slots=True)
class PagePosition:
    """A zero-based layout page and an optional stable content anchor."""

    anchor: str | None = None
    page: int = 0


FIRST_POSITION = PagePosition()


def resolve_page_position(
    *,
    override: PagePosition | None = None,
    anchored: PagePosition | None = None,
    stale: bool = False,
    stored: PagePosition | None = None,
    initial: PagePosition = FIRST_POSITION,
    fallback: PagePosition = FIRST_POSITION,
    upper_bound: int | None = None,
) -> PagePosition:
    """Choose a position, then clamp its page to the available bounds.

    An override wins over an anchor. Otherwise stale content uses the fallback;
    unchanged content uses the stored position or the initial position.
    """
    if override is not None:
        selected = override
    elif anchored is not None:
        selected = anchored
    elif stale:
        selected = fallback
    elif stored is not None:
        selected = stored
    else:
        selected = initial

    page = max(0, selected.page)
    if upper_bound is not None:
        page = min(page, max(0, upper_bound))
    return replace(selected, page=page)


class PagePositionPolicy(Protocol):
    """A callable selecting a position for navigation or content changes."""

    def __call__(
        self,
        *,
        override: PagePosition | None = None,
        anchored: PagePosition | None = None,
        stale: bool = False,
        stored: PagePosition | None = None,
        initial: PagePosition = FIRST_POSITION,
        fallback: PagePosition = FIRST_POSITION,
        upper_bound: int | None = None,
    ) -> PagePosition: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class InitialPage(Uncontrolled[int]):
    """Choose the initial content anchor, then let the runtime retain page turns."""

    initial: int = 0
    anchor: str | Ref | ElementRef[Any]


@dataclass(frozen=True, slots=True)
class PageEvent[ContextT = object](ActionEvent[ContextT]):
    """The reader asked a controlled pager to show another page."""

    page: int = 0
    """The requested zero-based page, already clamped to the pages that exist."""


@dataclass(frozen=True, slots=True)
class RoutedPage:
    """An application-owned page whose navigation goes to routes.

    `route` receives a clamped zero-based target page. `seek_route`, when supplied,
    returns one input route for a jump menu whose submitted value is the target page.
    The host validates input and owns authorization, state persistence, and redraws.

    Planning may call these factories repeatedly, including for discarded candidates.
    They must be safe to repeat; prefer deterministic encoding without registration.
    Only the returned routes go into the scene, so no Python callback survives delivery.
    """

    value: int
    route: Callable[[int], RouteRef]
    seek_route: Callable[[], RouteRef] | None = None
    jump_route: Callable[[int, int], RouteRef] | None = None
    """Point a form-opening button at a route from the resolved zero-based page and page count.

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


def validate_size(size: int, *, maximum: int | None = None, name: str = "page size") -> None:
    """Check a page or window size before using it as a slice bound."""
    if type(size) is not int or (maximum is not None and type(maximum) is not int):
        message = f"{name} and its maximum must be integers"
        raise ValueError(message)
    if size < 1:
        message = f"{name} must be positive"
        raise ValueError(message)
    if maximum is not None and size > maximum:
        message = f"{name} must be at most {maximum}"
        raise ValueError(message)


@dataclass(frozen=True, slots=True)
class Pagination:
    """Group source results and choose controls for a collection."""

    mode: Literal["auto", "numbered", "windows"]
    size: int = 10
    adjustable: bool = False
    maximum: int | None = None
    controls: NavFactory | None = None
    footer: bool = False

    def __post_init__(self) -> None:
        self.check_size(self.size)

    def check_size(self, size: int) -> None:
        """Validate an initial or requested page size against this policy."""
        validate_size(size, maximum=self.maximum)


def auto(
    *,
    size: int = 10,
    adjustable: bool = False,
    maximum: int | None = None,
    controls: NavFactory | None = None,
    footer: bool = False,
) -> Pagination:
    """Use numbered pages for complete random-access groups, windows otherwise."""
    return Pagination("auto", size, adjustable, maximum, controls, footer)


def numbered(
    *,
    size: int = 10,
    adjustable: bool = False,
    maximum: int | None = None,
    controls: NavFactory | None = None,
    footer: bool = False,
) -> Pagination:
    """Require complete offset-addressable pages."""
    return Pagination("numbered", size, adjustable, maximum, controls, footer)


def windows(
    *,
    size: int = 10,
    adjustable: bool = False,
    maximum: int | None = None,
    controls: NavFactory | None = None,
    footer: bool = False,
) -> Pagination:
    """Follow source links without exposing page numbers."""
    return Pagination("windows", size, adjustable, maximum, controls, footer)


class ReadingPosition(Reactive):
    """The rendered part and item offset accepted by the delivery target."""

    part: int = state(0)
    parts: int = state(1)
    first: int = state(0)

    sequence: int = state(0)

    def deliver(self, part: int, parts: int, first: int, sequence: int) -> None:
        sequence = max(sequence, self.sequence)
        if (self.part, self.parts, self.first, self.sequence) != (part, parts, first, sequence):
            with transaction():
                self.part, self.parts, self.first, self.sequence = part, parts, first, sequence


@dataclass(frozen=True, slots=True, kw_only=True)
class Continuation(InitialPage):
    """Let one logical page own the controls for all its rendered parts."""

    revision: int
    sequence: int
    controls: NavFactory
    displayed: ReadingPosition = field(compare=False, repr=False)
