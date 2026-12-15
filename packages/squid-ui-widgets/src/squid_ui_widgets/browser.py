"""Present a browsing session as an overview or focused detail."""

from collections.abc import Callable, Iterator, Sequence
from functools import partial
from typing import override

import squid_ui as ui
from squid_reactivity import untracked
from squid_reactivity.resources import PendingMode, resource
from squid_ui import nav, pages
from squid_ui.authoring.semantic import Action, ControlOverflow, DocumentLike, LayoutNode, Link, RoutedAction
from squid_ui.content.text import Text, TextLike
from squid_ui.factories import (
    action,
    bullet,
    bullets,
    choice,
    choices,
    heading,
    paragraph,
    stack,
)
from squid_ui.factories import (
    actions as build_actions,
)
from squid_ui.interactions import ActionEventView, ChoiceEvent, PressEvent
from squid_ui.interactions.commands import CommandLike
from squid_ui.sources import (
    BatchSource,
    Chronology,
    LoadedBatch,
    list_source,
)
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._content import ContentLike, normalize_content, require_key
from squid_ui_widgets._source_page import (
    DEFAULT_LOADING_COPY,
    LoadingCopy,
    PageOverflow,
    SourceBindings,
    SourcePage,
    step_labels,
)
from squid_ui_widgets.browsing import BrowseSession

type BrowserDetail[ItemT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = Callable[
    [ItemT], ContentLike[RenderTargetT, ContextT]
]
type BrowserOverview[ItemT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = Callable[
    [LoadedBatch[ItemT]], ContentLike[RenderTargetT, ContextT]
]


class Browser[ItemT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object](
    SourcePage[ItemT, RenderTargetT, ContextT]
):
    """Browse a batch source and open one item's detail content.

    The list shows your overview, a bullet per item, an item picker, then navigation.
    An empty batch shows `empty` in place of the bullets and picker. Opening an item
    replaces the list with its detail. The row below starts with Previous and Next
    when there are other items, followed by `entry_actions` and Back. Keep item
    actions to two so all five buttons fit on one Discord row.

    Back returns to the list. Set `refresh_on_back` to reread the current page on return.
    Supply `on_back` to choose another destination and keep
    the session's focus. For time-sorted lists, `chronology` labels page and item steps
    Newer and Older. Each batch is one page; `overflow` says what a page that cannot
    fit does. With `PageOverflow.KEEP`, each picker label doubles as the compact
    form of its row, so shortening summaries preserves every choice.
    Use pages.numbered for direct jumps, or pages.windows to follow source links.

    The session owns navigation and focus. The detail factory runs through an atomic
    resource on focus changes and must be safe to retry. Refreshing the same item
    retains its detail component, which owns refresh of its domain data.
    """

    def __init__(
        self,
        source: BatchSource[ItemT] | BrowseSession[ItemT] | Sequence[ItemT],
        *,
        key: str = "browser",
        identity: Callable[[ItemT], str] | None = None,
        label: Callable[[ItemT], TextLike],
        detail: BrowserDetail[ItemT, RenderTargetT, ContextT],
        summary: Callable[[ItemT], TextLike] | None = None,
        entry_actions: Callable[[ItemT], Sequence[Action[ContextT] | RoutedAction | Link]] | None = None,
        overview: BrowserOverview[ItemT, RenderTargetT, ContextT] | None = None,
        pagination: pages.Pagination | None = None,
        title: TextLike | None = None,
        empty: ContentLike[RenderTargetT, ContextT] | None = None,
        overflow: PageOverflow = PageOverflow.SPLIT,
        copy: LoadingCopy = DEFAULT_LOADING_COPY,
        chronology: Chronology | None = None,
        on_back: CommandLike[PressEvent[ContextT]] | None = None,
        refresh_on_back: bool = False,
    ) -> None:
        title = None if title is None else Text(title)
        self.key = require_key(key, name="Browser.key")
        if isinstance(source, BrowseSession):
            if pagination is not None:
                message = "configure pagination on the supplied session"
                raise ValueError(message)
            self.session = source
        else:
            if identity is None:
                message = "Browser requires identity when given a source"
                raise ValueError(message)
            if isinstance(source, Sequence):
                source = list_source(source, fixed_groups=True)
            self.session = BrowseSession(source, identity=identity, pagination=pagination)
        self.label = label
        self.detail = detail
        self.summary = summary
        self.entry_actions = entry_actions
        self.overview = overview
        self.title = title
        self.empty = None if empty is None else normalize_content(empty, name="Browser.empty")
        self.overflow = overflow
        self.copy = copy
        self.chronology = chronology
        self.on_back = on_back
        self.refresh_on_back = refresh_on_back

    @property
    def opened(self) -> ItemT | None:
        return self.session.focused_item

    @resource(pending=PendingMode.ATOMIC)
    async def detail_content(self) -> ContentLike[RenderTargetT, ContextT] | None:
        """The detail content for the focused item."""
        # Only a focus change replaces the child. Refreshing the same item leaves its
        # editor state intact; the child owns refresh of its own domain data.
        _visit = self.session.visit
        key = self.session.focus
        with untracked():
            item = self.session.focused_item
        if key is None or item is None:
            return None
        content = self.detail(item)
        # A visit can be rendered many times, even before its first successful delivery.
        return tuple(content) if isinstance(content, Iterator) else content

    async def _selected(self, revision: int, event: ChoiceEvent) -> None:
        if len(event.selected) == 1:
            self.session.open(event.selected[0], revision=revision)

    async def return_to_overview(self, event: ActionEventView) -> None:
        """Close the current detail and reveal its row in the overview."""
        await self._back_at(self.session.revision, event)

    async def _back_at(self, revision: int, event: ActionEventView, *, refresh: bool = False) -> None:
        if revision != self.session.revision:
            return
        if self.session.focus is not None:
            self.session.back(revision=revision)
            if refresh:
                self.session.refresh()

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        ui.provide(nav.current, self.session)
        current = self.session.snapshot
        bindings = self._bindings()
        if current is None:
            content = ()
        elif current.focus is not None:
            item = self.session.focused_item
            assert item is not None
            content = self._render_detail(current.loaded, item, bindings)
        else:
            content = self._render_overview(current.loaded, bindings)
        return stack(
            heading(self.title) if self.title is not None else None,
            *content,
            *bindings.feedback(self.copy, quiet_refresh=True),
        )

    def _render_overview(
        self, loaded: LoadedBatch[ItemT], bindings: SourceBindings[ItemT]
    ) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        """Render overview content, item selection, and navigation."""
        chrome = bindings.chrome
        items = loaded.batch.items
        extra = normalize_content(self.overview(loaded), name="Browser.overview") if self.overview is not None else ()
        if items:
            labels = tuple(self.label(item) for item in items)
            compact = self.overflow is PageOverflow.KEEP and self.summary is not None
            listing = self.overflow.listing(
                bullets(
                    *(
                        bullet(
                            self.summary(item) if self.summary is not None else label,
                            key=key,
                            fallbacks=(label,) if compact else (),
                        )
                        for key, item, label in zip(loaded.keys, items, labels, strict=True)
                    ),
                    key=f"{self.key}.items",
                    page=bindings.continuation(self.chronology),
                ),
                fetch_size=self.page_size,
                chrome=chrome,
            )
            picker = choices(
                *(choice(label, key=key) for key, label in zip(loaded.keys, labels, strict=True)),
                key=f"{self.key}.open",
                on_change=partial(self._selected, self.session.revision),
                minimum=1,
                maximum=1,
            ).windowed(listing)
            content = (picker,)
        else:
            content = self.empty if self.empty is not None else (paragraph(chrome.no_entries),)
        return *extra, *content, *bindings.footer()

    def _render_detail(
        self, loaded: LoadedBatch[ItemT], item: ItemT, bindings: SourceBindings[ItemT]
    ) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        """Render one opened item and its local actions."""
        chrome = bindings.chrome
        items = loaded.batch.items
        detail_value = self.detail_content.value
        assert detail_value is not None
        detail = normalize_content(detail_value, name="Browser.detail")
        previous_label, next_label = step_labels(chrome, self.chronology)
        show_steps = len(items) > 1 or loaded.batch.has_previous or loaded.batch.has_next
        entry_actions = tuple(self.entry_actions(item)) if self.entry_actions is not None else ()
        return (
            *detail,
            build_actions(
                show_steps
                and action(
                    previous_label,
                    partial(bindings.move, "previous-item", self.session.revision),
                    key=f"{self.key}.item-previous",
                    available=self.session.can_step(-1),
                ),
                show_steps
                and action(
                    next_label,
                    partial(bindings.move, "next-item", self.session.revision),
                    key=f"{self.key}.item-next",
                    available=self.session.can_step(1),
                ),
                *entry_actions,
                action(
                    chrome.back,
                    self.on_back or partial(self._back_at, self.session.revision, refresh=self.refresh_on_back),
                    key=f"{self.key}.back",
                ),
                key=f"{self.key}.detail-navigation",
                overflow=ControlOverflow.WRAP,
            ),
        )


__all__ = ["Browser", "BrowserDetail", "BrowserOverview"]
