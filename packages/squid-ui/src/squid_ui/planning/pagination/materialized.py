"""Bind controls for a planned region to its page owner and presentation session."""

from dataclasses import dataclass, replace
from typing import Self, override

from squid_ui.chrome import Chrome
from squid_ui.interactions import ActionEvent, PressEvent
from squid_ui.interactions.handlers import _HandlerBinder, _HandlerComposition
from squid_ui.interactions.ownership import Controlled, Ownership, Uncontrolled, bind_ownership
from squid_ui.layout import Fact, Known, PageCoordinate
from squid_ui.pages import FIRST_PAGE, PageEvent, PageOwnership, PagePosition, RoutedPage
from squid_ui.planning.pagination.navigation import NavigationContext, NavigationState
from squid_ui.presentation_state import PresentationState
from squid_ui.routing import RouteRef

MATERIALIZED_PREVIOUS_KEY = "__cursor_previous"
MATERIALIZED_NEXT_KEY = "__cursor_next"
MATERIALIZED_SEEK_KEY = "__cursor_seek"


@dataclass(frozen=True, slots=True)
class PageCommit(_HandlerComposition):
    """Send a page turn on one materialized pager to whoever owns its page.

    An uncontrolled page request is staged until delivery commits the display.
    A controlled page goes to the application's `on_change`, which decides whether
    to accept it.
    """

    owner: Ownership[int, PageEvent]
    key: str
    extent: int
    session: PresentationState

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        owner = bind_ownership(self.owner, binder)
        return replace(self, owner=owner) if owner is not self.owner else self

    async def __call__(self, event: ActionEvent, page: int) -> None:
        page = max(0, min(page - 1, self.extent - 1))
        match self.owner:
            case Controlled(on_change=on_change):
                await on_change(event.recast(PageEvent, page))
            case Uncontrolled():
                # No explicit acknowledgement: the frontend answers the press by editing the
                # message in place, so a page turn costs one response instead of two.
                self.session.request_cursor(self.key, PagePosition(page=page))
                event.invalidate()


@dataclass(frozen=True, slots=True)
class TurnPage(_HandlerComposition):
    """Move to a page fixed when the button was drawn.

    Previous and Next step from the page on screen, not from the stored cursor, so a
    press always means "the page next to the one the reader sees".
    """

    commit: PageCommit
    page: int

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        commit = binder.composition(self.commit)
        return replace(self, commit=commit) if commit is not self.commit else self

    async def __call__(self, event: PressEvent) -> None:
        await self.commit(event, self.page)


def materialized_navigation(
    key: str,
    position: PagePosition,
    extent: int,
    selection: PageCoordinate | None,
    count: Fact[int],
    chrome: Chrome,
    session: PresentationState,
    owner: PageOwnership = FIRST_PAGE,
    *,
    route_prefix: str | None = None,
) -> NavigationContext:
    """Bind legal destinations while exposing only established ordinal/count facts."""
    page = position.page
    state = NavigationState(
        key=key,
        has_previous=page > 0,
        has_next=page < extent - 1,
        backward=True,
        previous_label=chrome.previous,
        next_label=chrome.next,
        previous_key=f"{MATERIALIZED_PREVIOUS_KEY}.{key}",
        next_key=f"{MATERIALIZED_NEXT_KEY}.{key}",
        index=selection.index.value if selection is not None and isinstance(selection.index, Known) else None,
        extent=count.value if isinstance(count, Known) else None,
        seek_key=f"{MATERIALIZED_SEEK_KEY}.{key}",
        seek_label=chrome.jump_to_page,
        page_option=chrome.page_option,
    )
    seekable = state.index is not None and state.extent is not None
    if route_prefix is not None:
        return NavigationContext(
            state,
            RouteRef(f"{route_prefix}.{max(0, page - 1)}"),
            RouteRef(f"{route_prefix}.{min(extent - 1, page + 1)}"),
            chrome=chrome,
        )
    if isinstance(owner, RoutedPage):
        return NavigationContext(
            state,
            owner.route(max(0, page - 1)),
            owner.route(min(extent - 1, page + 1)),
            owner.seek_route() if seekable and owner.seek_route is not None else None,
            owner.jump_route(page, extent) if seekable and owner.jump_route is not None else None,
            chrome=chrome,
        )
    commit = PageCommit(owner, key, extent, session)
    number = page + 1
    return NavigationContext(
        state,
        TurnPage(commit, number - 1),
        TurnPage(commit, number + 1),
        commit if seekable else None,
        chrome=chrome,
    )
