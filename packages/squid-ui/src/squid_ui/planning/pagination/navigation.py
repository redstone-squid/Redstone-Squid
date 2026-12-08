"""Build navigation controls for complete content and asynchronously loaded batches.

Both kinds of pager expose `NavigationState`, which describes the visible position
and available movements. `NavigationContext` adds handlers so a factory can build
buttons or a jump menu without knowing how the content is loaded. Page numbers
are separate from cursor offsets: a source cursor may address items, not pages.

A materialized pager is one whose content the planner already holds, such as a
`.paged()` region or an option window. contextual chrome builds its controls during
planning, and `PageCommit` sends each page turn to whoever owns the page: the
presentation session, or the application through `Controlled.on_change`.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from enum import StrEnum
from typing import Any, Self, cast, override

from squid_ui.authoring import semantic as sem
from squid_ui.chrome import DEFAULT_CHROME, Chrome
from squid_ui.content.text import TextLike
from squid_ui.context_keys import ContextKey
from squid_ui.interactions import ActionEvent, ActionMode, ChoiceEvent, PressEvent, SubmitEvent
from squid_ui.interactions.forms import FormSpec, IntField
from squid_ui.interactions.handlers import _HandlerBinder, _HandlerComposition
from squid_ui.interactions.ownership import Controlled, Ownership, Uncontrolled, bind_ownership
from squid_ui.layout import Fact, Known, PageCoordinate
from squid_ui.pages import FIRST_PAGE, PageEvent, PageOwnership, PagePosition, RoutedPage
from squid_ui.presentation_state import PresentationState
from squid_ui.sources import CountPrecision
from squid_ui.target_types import Renderable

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
        page = max(0, min(page, self.extent - 1))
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


@dataclass(frozen=True, slots=True)
class SeekPageSelection(_HandlerComposition):
    """Seek to the page a jump menu's chosen key names."""

    seek: Callable[[ActionEvent, int], Awaitable[None]]

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        # A component's own seek method needs no binding; a pager's commit may hold a
        # frontend-specific on_change.
        if isinstance(self.seek, _HandlerComposition):
            seek = binder.composition(self.seek)
            return replace(self, seek=seek) if seek is not self.seek else self
        return self

    async def __call__(self, event: ChoiceEvent) -> None:
        if event.selected:
            await self.seek(event, int(event.selected[0]))


@dataclass(frozen=True, slots=True)
class SubmitPageJump(_HandlerComposition):
    seek: Callable[[ActionEvent, int], Awaitable[None]]

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        if isinstance(self.seek, _HandlerComposition):
            seek = binder.composition(self.seek)
            return replace(self, seek=seek) if seek is not self.seek else self
        return self

    async def __call__(self, event: SubmitEvent) -> None:
        await self.seek(event, cast(int, event.values["page"]) - 1)


class NavigationUnit(StrEnum):
    ITEMS = "items"
    GROUPS = "groups"
    PAGES = "pages"


@dataclass(frozen=True, slots=True)
class NavigationState:
    """Proven cursor facts with no interaction handlers."""

    key: str
    has_previous: bool
    has_next: bool
    backward: bool
    previous_label: TextLike
    next_label: TextLike
    previous_key: str
    next_key: str
    extent: int | None = None
    """Exact extent in `unit`, when known."""
    index: int | None = None
    """Zero-based position in `unit`, when known."""
    visible_range: tuple[int, int] | None = None
    total: int | None = None
    count: CountPrecision = CountPrecision.NONE
    seek_key: str = ""
    seek_label: TextLike = ""
    """Placeholder for a jump control, resolved from chrome by whoever built this."""
    unit: NavigationUnit = NavigationUnit.PAGES
    page_option: Callable[[int], TextLike] | None = None
    """Labels one jump entry, called with a 1-based page number."""


@dataclass(frozen=True, slots=True)
class NavigationContext:
    """Cursor facts and navigation bindings: Python callbacks or persistent route IDs."""

    state: NavigationState
    on_previous: Callable[..., Awaitable[None]] | str
    on_next: Callable[..., Awaitable[None]] | str
    on_seek: Callable[[ActionEvent, int], Awaitable[None]] | str | None = None
    """Jump to a zero-based page, or `None` when the source cannot address one.

    Sources must declare seeking. Rendered-page jumps additionally require established
    ordinal and total facts for this capture.
    """

    chrome: Chrome = dataclass_field(default=DEFAULT_CHROME, kw_only=True)
    available: bool = dataclass_field(default=True, kw_only=True)
    jump_route: str | None = None
    """Persistent button route that opens a page-number form, when provided by the host."""
    fetch_size: sem.FormTrigger | None = dataclass_field(default=None, kw_only=True)
    """Optional batch-size form to include alongside the navigation buttons."""

    @property
    def key(self) -> str:
        return self.state.key

    @property
    def has_previous(self) -> bool:
        return self.state.has_previous

    @property
    def has_next(self) -> bool:
        return self.state.has_next

    @property
    def index(self) -> int | None:
        return self.state.index

    @property
    def extent(self) -> int | None:
        return self.state.extent


type NavNode = Renderable[Any]
"""Portable or target-owned navigation supplied by a host."""
type NavFactory = Callable[[NavigationContext], Sequence[NavNode]]
type PlannedNav = Callable[[NavigationContext], Sequence[NavNode]]
"""A navigation factory used during planning, which may also return V2 structures."""

NAV_FACTORY_CONTEXT = ContextKey[NavFactory]("nav_factory")


def page_jump_form(
    page: int, pages: int, *, title: TextLike | None = None, chrome: Chrome = DEFAULT_CHROME
) -> FormSpec:
    """Ask for a 1-based page number; ``page`` is the zero-based current page.

    Routed hosts can present this schema and pass the parsed ``page`` minus one
    to their existing seek transition. Revalidate against current data on submit.
    """
    if pages < 1 or not 0 <= page < pages:
        msg = "page must address one of the available pages"
        raise ValueError(msg)
    return FormSpec(
        chrome.jump_to_page if title is None else title,
        (
            IntField(
                key="page",
                chrome=chrome,
                label=chrome.page_jump_number,
                description=chrome.page_jump_range(pages),
                minimum=1,
                maximum=pages,
                default=page + 1,
            ),
        ),
    )


@dataclass(frozen=True, slots=True)
class SubmitFetchSize(_HandlerComposition):
    change: Callable[[ActionEvent, int], Awaitable[None]]

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        if isinstance(self.change, _HandlerComposition):
            change = binder.composition(self.change)
            return replace(self, change=change) if change is not self.change else self
        return self

    async def __call__(self, event: SubmitEvent) -> None:
        await self.change(event, cast(int, event.values["fetch_size"]))


def fetch_size_form(fetch_size: int, *, maximum: int | None = None, chrome: Chrome = DEFAULT_CHROME) -> FormSpec:
    """Ask for a positive item count, optionally bounded by the widget's capacity."""
    if fetch_size < 1 or (maximum is not None and fetch_size > maximum):
        message = "fetch_size must be positive and no greater than maximum"
        raise ValueError(message)
    return FormSpec(
        chrome.items_per_page,
        (
            IntField(
                key="fetch_size",
                label=chrome.items_per_page,
                minimum=1,
                maximum=maximum,
                default=fetch_size,
                chrome=chrome,
            ),
        ),
    )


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
            f"{route_prefix}.{max(0, page - 1)}",
            f"{route_prefix}.{min(extent - 1, page + 1)}",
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
    return NavigationContext(
        state,
        TurnPage(commit, page - 1),
        TurnPage(commit, page + 1),
        commit if seekable else None,
        chrome=chrome,
    )


__all__ = [
    "MATERIALIZED_NEXT_KEY",
    "MATERIALIZED_PREVIOUS_KEY",
    "MATERIALIZED_SEEK_KEY",
    "NAV_FACTORY_CONTEXT",
    "SEEK_OPTION_LIMIT",
    "NavFactory",
    "NavNode",
    "NavigationContext",
    "NavigationState",
    "NavigationUnit",
    "PageCommit",
    "PlannedNav",
    "SeekPageSelection",
    "SubmitPageJump",
    "TurnPage",
    "default_nav",
    "fetch_size_button",
    "fetch_size_form",
    "materialized_navigation",
    "page_jump_form",
    "page_jump_nav",
    "page_select_nav",
    "seek_pages",
]


def _controls(context: NavigationContext, *extra: sem.RoutedAction | sem.FormTrigger[Any]) -> sem.Actions[Any]:
    """Previous/Next buttons, then ``extra`` and the optional batch-size form."""
    state = context.state

    def control(
        label: TextLike, binding: Callable[..., Awaitable[None]] | str, key: str, available: bool
    ) -> sem.Action | sem.RoutedAction:
        return (
            sem.RoutedAction(key, label, binding, available=available)
            if isinstance(binding, str)
            else sem.Action(key, label, binding, available=available)
        )

    previous = (
        (
            control(
                state.previous_label, context.on_previous, state.previous_key, context.available and state.has_previous
            ),
        )
        if state.backward
        else ()
    )
    size = (context.fetch_size,) if context.fetch_size is not None else ()
    return sem.Actions(
        (
            *previous,
            control(state.next_label, context.on_next, state.next_key, context.available and state.has_next),
            *extra,
            *size,
        ),
        key=f"{state.next_key}.navigation",
    )


def default_nav(context: NavigationContext) -> Sequence[NavNode]:
    """Previous/Next buttons: the stock factory for every pager."""
    return (_controls(context),)


def fetch_size_button(
    key: str,
    fetch_size: int,
    on_change: Callable[[ActionEvent, int], Awaitable[None]],
    *,
    maximum: int | None = None,
    available: bool = True,
    chrome: Chrome = DEFAULT_CHROME,
) -> sem.FormTrigger:
    """Offer a portable form that changes an application's items-per-page value."""
    return sem.FormTrigger(
        f"{key}.fetch-size",
        chrome.items_per_page,
        FormSpec.of(
            fetch_size_form(fetch_size, maximum=maximum, chrome=chrome),
            on_submit=SubmitFetchSize(on_change),
            mode=ActionMode.REBASE,
        ),
        available=available,
    )


SEEK_OPTION_LIMIT = 25
"""Most pages a jump menu offers: Discord's select limit, and still a readable menu elsewhere."""


def seek_pages(page: int, extent: int) -> list[int]:
    """Which zero-based pages a jump menu should offer, always including ``page``."""
    if extent <= SEEK_OPTION_LIMIT:
        return list(range(extent))
    # Spread jump choices across the whole range so distant pages remain accessible.
    step = (extent - 1) / (SEEK_OPTION_LIMIT - 1)
    ladder = {round(index * step) for index in range(SEEK_OPTION_LIMIT)}
    if page not in ladder:
        # Trade the nearest rung for the visible page, so the menu can show it as selected
        # without growing past the option limit. The ends stay: they are the whole range.
        ladder.discard(min(ladder - {0, extent - 1}, key=lambda rung: abs(rung - page)))
        ladder.add(page)
    return sorted(ladder)


def page_select_nav(context: NavigationContext) -> Sequence[NavNode]:
    """`default_nav` plus a jump menu wherever the cursor can address a page.

    Opt in per mount (``nav=page_select_nav``): on Discord a menu costs a whole
    component row, so spending one on every pager is the host's call. Long ranges
    offer `seek_pages`: an evenly spaced ladder that keeps both ends and the visible page.
    """
    state, seek = context.state, context.on_seek
    if seek is None or state.index is None or state.extent is None or state.extent < 2 or state.page_option is None:
        return default_nav(context)
    label = state.page_option
    choices = tuple(sem.Choice(str(page), label(page + 1)) for page in seek_pages(state.index, state.extent))
    placeholder = state.seek_label or None
    picker = (
        sem.RoutedChoices(
            state.seek_key,
            choices,
            seek,
            placeholder=placeholder,
            selected=(str(state.index),),
            available=context.available,
        )
        if isinstance(seek, str)
        else sem.Choices(
            state.seek_key,
            choices,
            selection=Controlled((str(state.index),), SeekPageSelection(seek)),
            placeholder=placeholder,
            available=context.available,
        )
    )
    return (_controls(context), picker)


def page_jump_nav(context: NavigationContext) -> Sequence[NavNode]:
    """`default_nav` plus a button that opens a page-number form for an addressable pager.

    Opt in per mount (``nav=page_jump_nav``). Unlike a jump menu, the form accepts
    every page. A routed pager shows its host's `jump_route` button instead.
    """
    state, seek = context.state, context.on_seek
    if state.index is None or state.extent is None or state.extent < 2:
        return default_nav(context)
    label = state.seek_label or context.chrome.jump_to_page
    if context.jump_route is not None:
        return (
            _controls(
                context,
                sem.RoutedAction(f"{state.seek_key}.jump", label, context.jump_route, available=context.available),
            ),
        )
    if not callable(seek):
        return default_nav(context)
    trigger = sem.FormTrigger(
        f"{state.seek_key}.jump",
        label,
        FormSpec.of(
            page_jump_form(state.index, state.extent, title=label, chrome=context.chrome),
            on_submit=SubmitPageJump(seek),
            mode=ActionMode.REBASE,
        ),
        unavailable=context.chrome.page_jump_unavailable,
        available=context.available,
    )
    return (_controls(context, trigger),)
