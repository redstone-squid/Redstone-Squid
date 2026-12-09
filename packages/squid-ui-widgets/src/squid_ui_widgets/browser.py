"""Present a browsing session as an overview or focused detail."""

from collections.abc import Awaitable, Callable, Sequence
from functools import partial
from typing import override

from squid_reactivity import untracked
from squid_reactivity.operations import Failed
from squid_reactivity.resources import PendingMode, resource
from squid_ui.authoring.semantic import Action, Actions, ControlOverflow, DocumentLike, Link, ListItem, RoutedAction
from squid_ui.chrome import CHROME_CONTEXT, DEFAULT_CHROME
from squid_ui.content.text import Text, TextLike
from squid_ui.factories import (
    action,
    bullet,
    bullets,
    choice,
    choices,
    heading,
    note,
    stack,
)
from squid_ui.factories import (
    actions as build_actions,
)
from squid_ui.interactions import ActionEvent, ActionEventView, ChoiceEvent
from squid_ui.layout import element_ref
from squid_ui.planning.pagination.navigation import (
    NAV_FACTORY_CONTEXT,
    NavigationContext,
    NavNode,
    default_nav,
    fetch_size_button,
)
from squid_ui.runtime.definition import Component
from squid_ui.sources import (
    BatchSource,
    Chronology,
    LoadedBatch,
    Position,
    batch_footer,
)
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._content import ContentLike, normalize_content, require_key
from squid_ui_widgets._window import (
    DEFAULT_LOADING_COPY,
    LoadingCopy,
    PageOverflow,
    source_navigation_state,
    step_labels,
)
from squid_ui_widgets.browsing import BrowseSession, Movement

type BrowserDetail[ItemT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = Callable[
    [ItemT], ContentLike[RenderTargetT, ContextT]
]
type BrowserOverview[ItemT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = Callable[
    [LoadedBatch[ItemT]], ContentLike[RenderTargetT, ContextT]
]


# The item picker lists every item on the page. Past a select menu's option limit (25 on
# Discord), the picker would page on its own inside a page the reader thinks is whole.
_MAX_FETCH_SIZE = 25


class Browser[ItemT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object](Component[RenderTargetT, ContextT]):
    """Browse a batch source and open one item's detail content.

    The list shows your overview, a bullet per item, an item picker, then navigation.
    An empty batch shows `empty` in place of the bullets and picker. Opening an item
    replaces the list with its detail. The row below starts with Previous and Next
    when there are other items, followed by Back and `entry_actions`. Keep item
    actions to two so all five buttons fit on one Discord row.

    Back returns to the list. Set `refresh_on_back` to reread the current page on return.
    Supply `on_back` to choose another destination and keep
    the session's focus. For time-sorted lists, `chronology` labels page and item steps
    Newer and Older. Each batch is one page; `overflow` says what a page that cannot
    fit does. With `PageOverflow.KEEP`, each picker label doubles as the compact
    form of its row, so shortening summaries preserves every choice.
    `show_fetch_size` adds a form for changing the page size (1 to 25) and
    changing size returns to the beginning.

    The session owns navigation and focus. The detail factory runs through an atomic
    resource on focus changes and must be safe to retry. Refreshing the same item
    retains its detail component, which owns refresh of its domain data.
    """

    def __init__(
        self,
        source: BatchSource[ItemT] | BrowseSession[ItemT],
        *,
        key: str = "browser",
        identity: Callable[[ItemT], str] | None = None,
        label: Callable[[ItemT], TextLike],
        detail: BrowserDetail[ItemT, RenderTargetT, ContextT],
        summary: Callable[[ItemT], TextLike] | None = None,
        entry_actions: Callable[[ItemT], Sequence[Action | RoutedAction | Link]] | None = None,
        overview: BrowserOverview[ItemT, RenderTargetT, ContextT] | None = None,
        fetch_size: int = 10,
        title: TextLike | None = None,
        empty: ContentLike[RenderTargetT, ContextT] = "No entries",
        show_fetch_size: bool = False,
        overflow: PageOverflow = PageOverflow.SPLIT,
        copy: LoadingCopy = DEFAULT_LOADING_COPY,
        chronology: Chronology | None = None,
        on_back: Callable[[ActionEvent], Awaitable[None]] | None = None,
        refresh_on_back: bool = False,
    ) -> None:
        title = None if title is None else Text(title)
        self.key = require_key(key, name="Browser.key")
        if isinstance(source, BrowseSession):
            self.session = source
        else:
            if identity is None:
                message = "Browser requires identity when given a source"
                raise ValueError(message)
            self.session = BrowseSession(source, identity=identity, fetch_size=fetch_size)
        if not 1 <= self.session.fetch_size <= _MAX_FETCH_SIZE:
            message = f"Browser.fetch_size must be between 1 and {_MAX_FETCH_SIZE}"
            raise ValueError(message)
        self.identity = self.session.identity
        self.label = label
        self.detail = detail
        self.summary = summary
        self.entry_actions = entry_actions
        self.overview = overview
        self.title = title
        self.empty = normalize_content(empty, name="Browser.empty")
        self.show_fetch_size = show_fetch_size
        self.overflow = overflow
        self.copy = copy
        self.chronology = chronology
        self.on_back = on_back
        self.refresh_on_back = refresh_on_back

    @property
    def source(self) -> BatchSource[ItemT]:
        return self.session.source

    @property
    def opened(self) -> ItemT | None:
        return self.session.focused_item

    @resource(pending=PendingMode.ATOMIC)
    async def _detail(self) -> ContentLike[RenderTargetT, ContextT] | None:
        # Only a focus change replaces the child. Refreshing the same item leaves its
        # editor state intact; the child owns refresh of its own domain data.
        _visit = self.session.visit
        key = self.session.focus
        with untracked():
            item = self.session.focused_item
        return self.detail(item) if key is not None and item is not None else None

    @property
    def fetch_size(self) -> int:
        return self.session.fetch_size

    async def _resize(self, revision: int, _event: ActionEvent, fetch_size: int) -> None:
        if not 1 <= fetch_size <= _MAX_FETCH_SIZE:
            message = f"Browser.fetch_size must be between 1 and {_MAX_FETCH_SIZE}"
            raise ValueError(message)
        self.session.resize(fetch_size, revision=revision)

    async def refresh(self) -> None:
        self.session.move("refresh", revision=self.session.revision)
        if self.session.operation is not None:
            await self.session.operation

    async def _move(self, movement: Movement, revision: int, _event: ActionEvent) -> None:
        self.session.move(movement, revision=revision)

    async def _seek(self, revision: int, _event: ActionEvent, page: int) -> None:
        self.session.move("seek", revision=revision, position=Position(offset=page * self.fetch_size))

    async def _retry(self, revision: int, _event: ActionEvent) -> None:
        self.session.retry(revision=revision)

    async def _selected(self, revision: int, event: ChoiceEvent) -> None:
        if len(event.selected) == 1:
            self.session.open(event.selected[0], revision=revision)

    async def _back(self, event: ActionEventView) -> None:
        await self._back_at(self.session.revision, event)

    async def _back_at(self, revision: int, event: ActionEventView, *, refresh: bool = False) -> None:
        if revision != self.session.revision:
            return
        focused = self.session.focus
        self.session.back(revision=revision)
        if focused is not None:
            event.reveal(element_ref(ListItem, focused))
            if refresh:
                self.session.move("refresh", revision=self.session.revision)

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        current = self.session.snapshot
        operation = self.session.operation
        status = None if operation is None else operation.status
        failed = isinstance(status, Failed)
        status_text = self.copy.failed if failed else None
        if current is None:
            return self._status(status_text or self.copy.loading, retry=failed)
        if current.notice == "removed":
            status_text = self.copy.removed
        elif current.notice == "end":
            status_text = self.copy.end
        if current.focus is not None:
            item = self.session.focused_item
            assert item is not None
            return self._render_detail(current.loaded, item, status_text=status_text, retry=failed)
        return self._render_overview(current.loaded, status_text=status_text, retry=failed)

    def _status(self, message: TextLike, *, retry: bool = False) -> DocumentLike[RenderTargetT, ContextT]:
        """Render a source status without a stale batch."""
        return stack(
            heading(self.title) if self.title is not None else None,
            note(message),
            build_actions(
                action(self.copy.retry, partial(self._retry, self.session.revision), key=f"{self.key}.retry"),
                key=f"{self.key}.retry-row",
                overflow="menu",
            )
            if retry
            else None,
        )

    def _render_overview(
        self,
        loaded: LoadedBatch[ItemT],
        *,
        status_text: TextLike | None,
        retry: bool,
    ) -> DocumentLike[RenderTargetT, ContextT]:
        """Render overview content, item selection, and navigation."""
        chrome = self.inject(CHROME_CONTEXT, DEFAULT_CHROME)
        items = loaded.batch.items
        extra = normalize_content(self.overview(loaded), name="Browser.overview") if self.overview is not None else ()
        if items:
            labels = tuple(self.label(item) for item in items)
            compact = self.overflow is PageOverflow.KEEP and self.summary is not None
            listing = (
                self.overflow.listing(
                    bullets(
                        *(
                            bullet(
                                self.summary(item) if self.summary is not None else label,
                                key=self.identity(item),
                                fallbacks=(label,) if compact else (),
                            )
                            for item, label in zip(items, labels, strict=True)
                        ),
                        key=f"{self.key}.items",
                    ),
                    fetch_size=self.fetch_size,
                    chrome=chrome,
                ),
            )
            picker = choices(
                *(choice(label, key=self.identity(item)) for item, label in zip(items, labels, strict=True)),
                key=f"{self.key}.open",
                on_change=partial(self._selected, self.session.revision),
                minimum=1,
                maximum=1,
            )
        else:
            listing = self.empty
            picker = None
        return stack(
            heading(self.title) if self.title is not None else None,
            *extra,
            *listing,
            picker,
            *self._navigation(loaded),
            note(status_text) if status_text is not None else None,
            build_actions(
                action(self.copy.retry, partial(self._retry, self.session.revision), key=f"{self.key}.retry"),
                key=f"{self.key}.retry-row",
                overflow="menu",
            )
            if retry
            else None,
            note(footer) if (footer := batch_footer(chrome, self.source, loaded, self.fetch_size)) else None,
        )

    def _navigation(self, loaded: LoadedBatch[ItemT]) -> tuple[NavNode, ...]:
        """Bind shared source navigation facts to mounted handlers."""
        chrome = self.inject(CHROME_CONTEXT, DEFAULT_CHROME)
        nav = self.inject(NAV_FACTORY_CONTEXT, default_nav)
        state = source_navigation_state(
            loaded,
            self.source.capabilities,
            key=self.key,
            fetch_size=self.fetch_size,
            chrome=chrome,
            chronology=self.chronology,
        )
        size = (
            fetch_size_button(
                self.key,
                self.fetch_size,
                partial(self._resize, self.session.revision),
                maximum=_MAX_FETCH_SIZE,
                chrome=chrome,
            )
            if self.show_fetch_size
            else None
        )
        if state is None:
            return (Actions((size,), key=f"{self.key}.size-controls"),) if size is not None else ()
        return tuple(
            nav(
                NavigationContext(
                    state,
                    partial(self._move, "previous", self.session.revision),
                    partial(self._move, "next", self.session.revision),
                    partial(self._seek, self.session.revision) if state.extent is not None else None,
                    chrome=chrome,
                    fetch_size=size,
                )
            )
        )

    def _render_detail(
        self,
        loaded: LoadedBatch[ItemT],
        item: ItemT,
        *,
        status_text: TextLike | None,
        retry: bool,
    ) -> DocumentLike[RenderTargetT, ContextT]:
        """Render one opened item and its local actions."""
        chrome = self.inject(CHROME_CONTEXT, DEFAULT_CHROME)
        items = loaded.batch.items
        detail_value = self._detail.value
        assert detail_value is not None
        detail = normalize_content(detail_value, name="Browser.detail")
        previous_label, next_label = step_labels(chrome, self.chronology)
        entry_actions = tuple(self.entry_actions(item)) if self.entry_actions is not None else ()
        return stack(
            heading(self.title) if self.title is not None else None,
            *detail,
            build_actions(
                (len(items) > 1 or loaded.batch.has_previous or loaded.batch.has_next)
                and action(
                    previous_label,
                    partial(self._move, "previous-item", self.session.revision),
                    key=f"{self.key}.item-previous",
                    available=self.session.can_step(-1),
                ),
                (len(items) > 1 or loaded.batch.has_previous or loaded.batch.has_next)
                and action(
                    next_label,
                    partial(self._move, "next-item", self.session.revision),
                    key=f"{self.key}.item-next",
                    available=self.session.can_step(1),
                ),
                action(
                    chrome.back,
                    self.on_back or partial(self._back_at, self.session.revision, refresh=self.refresh_on_back),
                    key=f"{self.key}.back",
                ),
                *entry_actions,
                key=f"{self.key}.detail-navigation",
                overflow=ControlOverflow.WRAP,
            ),
            note(status_text) if status_text is not None else None,
            build_actions(
                action(self.copy.retry, partial(self._retry, self.session.revision), key=f"{self.key}.retry"),
                key=f"{self.key}.retry-row",
                overflow="menu",
            )
            if retry
            else None,
        )


__all__ = ["Browser", "BrowserDetail", "BrowserOverview"]
