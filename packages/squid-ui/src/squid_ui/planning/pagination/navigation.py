"""Build navigation controls for complete content and asynchronously loaded batches.

Both kinds of pager expose `NavigationState`, which describes the visible position
and available movements. `NavigationContext` adds handlers so a factory can build
buttons or a jump menu without knowing how the content is loaded. Page numbers
are separate from cursor offsets: a source cursor may address items, not pages.

"""

from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from enum import StrEnum
from typing import Any, Self, cast, override

from squid_ui.authoring import semantic as sem
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.text import TextLike
from squid_ui.interactions import ActionEvent, ActionMode, ChoiceEvent, SubmitEvent
from squid_ui.interactions.commands import CommandPolicy
from squid_ui.interactions.forms import FieldError, FormSpec, IntField
from squid_ui.interactions.handlers import _HandlerBinder, _HandlerComposition
from squid_ui.interactions.ownership import Controlled
from squid_ui.sources import CountPrecision
from squid_ui.target_types import Renderable

NAVIGATION_MODE = ActionMode.REBASE
"""Dispatch mode for Previous, Next, Back and jumps.

A redraw that leaves the reader where they were, such as a card gaining its images,
must not turn a press on the earlier draw into a no-op. Rebasing runs the control's
current binding, so a step always moves from the position the reader can see now.
"""


@dataclass(frozen=True, slots=True)
class SeekPageSelection(_HandlerComposition):
    """Seek to the page a jump menu's chosen key names."""

    seek: Callable[[ActionEvent, int], Awaitable[None]]

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        seek = binder.composition(self.seek)
        return replace(self, seek=seek) if seek is not self.seek else self

    async def __call__(self, event: ChoiceEvent) -> None:
        if event.selected:
            await self.seek(event, int(event.selected[0]) + 1)


@dataclass(frozen=True, slots=True)
class SubmitPageJump(_HandlerComposition):
    seek: Callable[[ActionEvent, int], Awaitable[None]]

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        seek = binder.composition(self.seek)
        return replace(self, seek=seek) if seek is not self.seek else self

    async def __call__(self, event: SubmitEvent) -> None:
        await self.seek(event, cast(int, event.values["page"]))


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
    """Jump to a one-based page, or `None` when the source cannot address one.

    Sources must declare seeking. Rendered-page jumps additionally require established
    ordinal and total facts for this capture.
    """

    chrome: Chrome = dataclass_field(default=default_chrome, kw_only=True)
    available: bool = dataclass_field(default=True, kw_only=True)
    jump_route: str | None = None
    """Persistent button route that opens a page-number form, when provided by the host."""
    fetch_size: sem.FormTrigger | None = dataclass_field(default=None, kw_only=True)
    """Optional batch-size form to include alongside the navigation buttons."""

    on_configure: Callable[[SubmitEvent], Awaitable[None]] | None = None
    part: tuple[int, int] | None = None

    @property
    def page(self) -> int | None:
        return None if self.index is None else self.index + 1

    def _step(
        self, label: TextLike, binding: Callable[..., Awaitable[None]] | str, key: str, enabled: bool
    ) -> sem.Action | sem.RoutedAction:
        if isinstance(binding, str):
            return sem.RoutedAction(key, label, binding, available=self.available and enabled)
        return sem.Action(
            key,
            label,
            sem.Press(binding, CommandPolicy(NAVIGATION_MODE)),
            available=self.available and enabled,
        )

    def previous(self, label: TextLike | None = None) -> sem.Action | sem.RoutedAction | None:
        if not self.state.backward:
            return None
        return self._step(
            label or self.state.previous_label, self.on_previous, self.state.previous_key, self.has_previous
        )

    def next(self, label: TextLike | None = None) -> sem.Action | sem.RoutedAction:
        return self._step(label or self.state.next_label, self.on_next, self.state.next_key, self.has_next)

    def select(self) -> sem.Choices | sem.RoutedChoices | None:
        """Offer a representative set of destinations within the target's menu limit."""
        state, seek = self.state, self.on_seek
        if seek is None or state.index is None or state.extent is None or state.extent < 2 or state.page_option is None:
            return None
        label = state.page_option
        choices = tuple(sem.Choice(str(page), label(page + 1)) for page in seek_pages(state.index, state.extent))
        placeholder = state.seek_label or None
        return (
            sem.RoutedChoices(
                state.seek_key,
                choices,
                seek,
                placeholder=placeholder,
                selected=(str(state.index),),
                available=self.available,
            )
            if isinstance(seek, str)
            else sem.Choices(
                state.seek_key,
                choices,
                selection=Controlled((str(state.index),), SeekPageSelection(seek), CommandPolicy(NAVIGATION_MODE)),
                placeholder=placeholder,
                available=self.available,
            )
        )

    def render(self, factory: NavFactory) -> Sequence[NavNode]:
        """Accept a single authored row or several controls."""
        nodes = factory(self)
        return (nodes,) if isinstance(nodes, Renderable) else nodes

    def shows_position(self, nodes: Sequence[NavNode]) -> bool:
        for row in nodes:
            if isinstance(row, sem.Actions | sem.ActionRow):
                items = row.controls if isinstance(row, sem.ActionRow) else row.items
                if any(item.key == f"{self.state.seek_key}.jump" for item in items):
                    return True
        return False

    def jump(self) -> sem.FormTrigger | sem.RoutedAction | None:
        """Show the current position and open the page and size fields together."""
        page = self.page
        if (
            page is None
            or self.extent in (0, 1)
            or not (self.jump_route or callable(self.on_seek))
            or (self.extent is None and self.state.unit != NavigationUnit.GROUPS)
        ):
            return self.fetch_size
        label = f"{page} / {self.extent}" if self.extent is not None else self.chrome.page_option(page)
        if self.part is not None and self.extent is not None:
            label = f"{page} / {self.extent} · {self.part[0]}/{self.part[1]}"
        key = f"{self.state.seek_key}.jump"
        if self.jump_route is not None:
            return sem.RoutedAction(key, label, self.jump_route, available=self.available)
        assert callable(self.on_seek)
        size = self.fetch_size
        field = IntField(
            key="page",
            chrome=self.chrome,
            label=self.chrome.page_jump_number,
            minimum=1,
            maximum=self.extent if size is None else None,
            default=page,
        )

        def validate(values: Mapping[str, object]) -> Iterable[FieldError]:
            if size is None or self.state.count is not CountPrecision.EXACT or self.state.total is None:
                return
            new_size = cast(int, values["fetch_size"])
            target = cast(int, values["page"])
            last = max(1, (self.state.total + new_size - 1) // new_size)
            if target != page and target > last:
                yield FieldError(field, message=self.chrome.page_jump_range(last))

        spec = FormSpec(
            self.chrome.jump_to_page,
            (field, *size.spec.items) if size else (field,),
            validator=validate if size else None,
            on_submit=self.on_configure or SubmitPageJump(self.on_seek),
            mode=NAVIGATION_MODE,
        )
        return sem.FormTrigger(
            key, label, spec, unavailable=self.chrome.page_jump_unavailable, available=self.available
        )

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
type NavFactory = Callable[[NavigationContext], NavNode | Sequence[NavNode]]


def page_jump_form(
    page: int, pages: int, *, title: TextLike | None = None, chrome: Chrome = default_chrome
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
        change = binder.composition(self.change)
        return replace(self, change=change) if change is not self.change else self

    async def __call__(self, event: SubmitEvent) -> None:
        await self.change(event, cast(int, event.values["fetch_size"]))


def fetch_size_form(fetch_size: int, *, maximum: int | None = None, chrome: Chrome = default_chrome) -> FormSpec:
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


__all__ = [
    "SEEK_OPTION_LIMIT",
    "NavFactory",
    "NavNode",
    "NavigationContext",
    "NavigationState",
    "NavigationUnit",
    "SeekPageSelection",
    "SubmitPageJump",
    "auto_nav",
    "default_nav",
    "fetch_size_button",
    "fetch_size_form",
    "page_jump_form",
    "page_jump_nav",
    "page_select_nav",
    "seek_pages",
]


@dataclass(frozen=True, slots=True)
class NavigationActions(sem.Actions[Any]):
    """Page controls whose unavailable movements can be omitted on button-limited targets."""


def _controls(context: NavigationContext, *extra: sem.RoutedAction | sem.FormTrigger[Any]) -> sem.Actions[Any]:
    previous = context.previous()
    return NavigationActions(
        (
            *((previous,) if previous else ()),
            *extra,
            context.next(),
            *((context.fetch_size,) if not extra and context.fetch_size else ()),
        ),
        key=f"{context.state.next_key}.navigation",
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
    chrome: Chrome = default_chrome,
) -> sem.FormTrigger:
    """Offer a portable form that changes an application's items-per-page value."""
    return sem.FormTrigger(
        f"{key}.fetch-size",
        chrome.items_per_page,
        FormSpec.of(
            fetch_size_form(fetch_size, maximum=maximum, chrome=chrome),
            on_submit=SubmitFetchSize(on_change),
            mode=NAVIGATION_MODE,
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
    intervals = SEEK_OPTION_LIMIT - 1
    ladder = {(index * (extent - 1) + intervals // 2) // intervals for index in range(SEEK_OPTION_LIMIT)}
    if page not in ladder:
        # Trade the nearest rung for the visible page, so the menu can show it as selected
        # without growing past the option limit. The ends stay: they are the whole range.
        ladder.discard(min(ladder - {0, extent - 1}, key=lambda rung: (abs(rung - page), rung)))
        ladder.add(page)
    return sorted(ladder)


def page_select_nav(context: NavigationContext) -> Sequence[NavNode]:
    """`default_nav` plus a jump menu wherever the cursor can address a page.

    Opt in per mount (``controls=ui.nav.select``): on Discord a menu costs a whole
    component row, so spending one on every pager is the host's call. Long ranges
    offer `seek_pages`: an evenly spaced ladder that keeps both ends and the visible page.
    """
    picker = context.select()
    if picker is None:
        return default_nav(context)
    return (_controls(context), picker)


def page_jump_nav(context: NavigationContext) -> Sequence[NavNode]:
    """Put the page form between the two step buttons."""
    trigger = context.jump()
    return (_controls(context, trigger),) if trigger else default_nav(context)


def auto_nav(context: NavigationContext) -> Sequence[NavNode]:
    """Offer direct navigation when the host can address a page."""
    return page_jump_nav(context) if context.jump_route or callable(context.on_seek) else default_nav(context)
