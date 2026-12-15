"""Present a browsing session as an overview or focused detail."""

from collections.abc import Callable, Iterator, Sequence
from functools import partial
from typing import override

import squid_ui as ui
from squid_reactivity import untracked
from squid_reactivity.resources import PendingMode, resource
from squid_ui import nav, pages
from squid_ui.authoring.semantic import Boundary, Contextual, ControlOverflow, DocumentLike, LayoutNode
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
from squid_ui.sources import (
    BatchSource,
    Chronology,
    ListSource,
    LoadedBatch,
)
from squid_ui.target_types import RenderTarget, Structure
from squid_ui_widgets._content import ContentLike, normalize_content, require_key
from squid_ui_widgets._source_page import (
    DEFAULT_LOADING_COPY,
    BrowseControls,
    LoadingCopy,
    PageOverflow,
    SourcePage,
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
    when there are other items, followed by Back. Supply `toolbar` to lay out
    these controls with your own actions or choose another destination.

    The default Back returns to the list. Set `refresh_on_back` to reload it.
    For time-sorted lists, `chronology` labels page and item steps
    Newer and Older. Each batch is one page; `overflow` says what a page that cannot
    fit does. With `PageOverflow.KEEP`, each picker label doubles as the compact
    form of its row, so shortening summaries preserves every choice.
    Use pages.numbered for direct jumps, or pages.windows to follow source links.

    The session owns navigation and focus. The detail factory runs through an atomic
    resource and must be safe to retry. A refresh rebuilds static detail content.
    Details containing a child component retain their editor state for the same
    item and own refresh of their domain data.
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
        toolbar: Callable[[BrowseControls[ItemT]], LayoutNode[RenderTargetT, ContextT]] | None = None,
        overview: BrowserOverview[ItemT, RenderTargetT, ContextT] | None = None,
        pagination: pages.Pagination | None = None,
        title: TextLike | None = None,
        empty: ContentLike[RenderTargetT, ContextT] | None = None,
        overflow: PageOverflow = PageOverflow.SPLIT,
        copy: LoadingCopy = DEFAULT_LOADING_COPY,
        chronology: Chronology | None = None,
        refresh_on_back: bool = False,
    ) -> None:
        title = None if title is None else Text(title)
        self.key = require_key(key, name="Browser.key")
        if isinstance(source, BrowseSession):
            if pagination is not None or identity is not None:
                message = "configure pagination and identity on the supplied session"
                raise ValueError(message)
            self.session = source
        else:
            if identity is None:
                message = "Browser requires identity when given a source"
                raise ValueError(message)
            if isinstance(source, Sequence):
                source = ListSource(source, fixed_groups=True)
            self.session = BrowseSession(source, identity=identity, pagination=pagination)
        self.label = label
        self.detail = detail
        self.summary = summary
        self.toolbar = toolbar
        self.overview = overview
        self.title = title
        self.empty = None if empty is None else normalize_content(empty, name="Browser.empty")
        self.overflow = overflow
        self.copy = copy
        self.chronology = chronology
        self.refresh_on_back = refresh_on_back

    @property
    def opened(self) -> ItemT | None:
        return self.session.focused_item

    @resource(pending=PendingMode.ATOMIC)
    async def detail_content(self) -> ContentLike[RenderTargetT, ContextT] | None:
        """The detail content for the focused item."""
        _visit = self.session.visit
        if self.session.focus is None:
            return None
        with untracked():
            current = self.session.snapshot
            assert current is not None and current.focus_index is not None
            item = current.loaded.batch.items[current.focus_index]
        content = self.detail(item)
        # A visit can be rendered many times, even before its first successful delivery.
        if isinstance(content, Iterator):
            content = tuple(content)

        # A child editor owns its data and must survive a same-key refresh.
        # Static layouts depend on the accepted batch as well as the visit.
        pending: list[object] = list(normalize_content(content, name="Browser.detail"))
        while pending:
            node = pending.pop()
            if isinstance(node, ui.Component | Boundary) or (isinstance(node, Contextual) and node.components):
                return content
            pending.extend(child for _, child in Structure.children(node))
        _revision = self.session.revision
        return content

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        ui.provide(nav.current, self.session)
        bindings = self.session.controls(key=self.key, chronology=self.chronology)
        loaded = bindings.loaded
        if loaded is None:
            content = ()
        elif bindings.snapshot is not None and bindings.snapshot.focus_index is not None:
            content = self._render_detail(bindings)
        else:
            content = self._render_overview(loaded, bindings)
        return stack(
            heading(self.title) if self.title is not None else None,
            *content,
            *bindings.feedback(self.copy, quiet_refresh=True),
        )

    def _render_overview(
        self, loaded: LoadedBatch[ItemT], bindings: BrowseControls[ItemT]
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
                    page=bindings.continuation(),
                ),
                fetch_size=self.page_size,
                chrome=chrome,
            )
            picker = choices(
                *(choice(label, key=key) for key, label in zip(loaded.keys, labels, strict=True)),
                key=f"{self.key}.open",
                on_change=bindings.choose,
                minimum=1,
                maximum=1,
            ).windowed(listing)
            content = (picker,)
        else:
            content = self.empty if self.empty is not None else (paragraph(chrome.no_entries),)
        return *extra, *content, *bindings.footer()

    def _render_detail(self, bindings: BrowseControls[ItemT]) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        """Render one opened item and its local actions."""
        detail_value = self.detail_content.value
        assert detail_value is not None
        detail = normalize_content(detail_value, name="Browser.detail")
        if self.toolbar is not None:
            return *detail, self.toolbar(bindings)
        return (
            *detail,
            build_actions(
                *bindings.item_steps(),
                action(
                    bindings.chrome.back,
                    partial(bindings.back, refresh=self.refresh_on_back),
                    key=f"{self.key}.back",
                ),
                key=f"{self.key}.detail-navigation",
                overflow=ControlOverflow.WRAP,
            ),
        )


__all__ = ["Browser", "BrowserDetail", "BrowserOverview"]
