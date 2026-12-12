"""An explicitly asynchronous ranking component backed by a batch source."""

from collections.abc import Callable
from typing import override

from squid_ui import nav, pages
from squid_ui.authoring.semantic import DocumentLike, LayoutNode, List, ListItem
from squid_ui.chrome import CHROME_CONTEXT, DEFAULT_CHROME
from squid_ui.content.text import Text, TextLike
from squid_ui.factories import heading, stack
from squid_ui.sources import (
    ORIGIN,
    BatchSource,
    CountPrecision,
    Position,
)
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._content import ContentLike, normalize_content, require_key
from squid_ui_widgets._source_page import (
    DEFAULT_LOADING_COPY,
    LoadingCopy,
    PageOverflow,
    SourceBindings,
    SourcePage,
)
from squid_ui_widgets.browsing import BrowseSession
from squid_ui_widgets.ranked import Projector, RankedEntry, RankedRows

type SourceContentHook[RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = (
    ContentLike[RenderTargetT, ContextT] | Callable[[int | None], ContentLike[RenderTargetT, ContextT]]
)


class SourceRankedList[EntryT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object](
    SourcePage[RankedEntry | EntryT, RenderTargetT, ContextT]
):
    """Render source-ordered ranking batches, retaining the last page during reloads.

    The source's absolute offset determines row numbers. Header and footer callbacks
    receive None when the source does not supply a total count. Each batch is one page.
    Use an adjustable pagination policy to let readers change the page size.
    """

    def __init__(
        self,
        source: BatchSource[RankedEntry | EntryT],
        *,
        key: str,
        pagination: pages.Pagination | None = None,
        identity: Projector[EntryT],
        label: Projector[EntryT] | None = None,
        value: Projector[EntryT] | None = None,
        title: TextLike | None = None,
        header: SourceContentHook[RenderTargetT, ContextT] | None = None,
        footer: SourceContentHook[RenderTargetT, ContextT] | None = None,
        empty: ContentLike[RenderTargetT, ContextT] = "No entries",
        initial_position: Position = ORIGIN,
        overflow: PageOverflow = PageOverflow.SPLIT,
        copy: LoadingCopy = DEFAULT_LOADING_COPY,
    ) -> None:
        title = None if title is None else Text(title)
        self.key = require_key(key, name="SourceRankedList.key")
        self.rows = RankedRows(label, value, identity)
        self.title = title
        self.header = header
        self.footer = footer
        self.empty = normalize_content(empty, name="SourceRankedList.empty")
        self.session = BrowseSession(
            source,
            pagination=pagination,
            identity=self.rows.identity_of,
            initial_position=initial_position,
        )

        self.overflow = overflow
        self.copy = copy

    def _hook(
        self, hook: SourceContentHook[RenderTargetT, ContextT], total: int | None, *, name: str
    ) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        """Resolve and normalize source-aware header or footer content."""
        value = hook(total) if callable(hook) else hook
        return normalize_content(value, name=name)

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        """Render ready, pending, or failed ranking state."""
        self.provide(nav.current, self.session)
        current = self.session.snapshot
        bindings = SourceBindings(self.session, self.key)
        feedback = bindings.feedback(self.copy)
        title = heading(self.title) if self.title is not None else None
        if current is None:
            return stack(title, *feedback)
        loaded = current.loaded
        chrome = self.inject(CHROME_CONTEXT, DEFAULT_CHROME)
        batch = loaded.batch
        capabilities = self.source.capabilities
        total = batch.item_count if capabilities.count is not CountPrecision.NONE else None
        body = (
            (
                self.overflow.listing(
                    List(
                        tuple(
                            ListItem(self.session.identity(batch.items[index]), line)
                            for index, line in enumerate(self.rows.lines(batch.items, batch.position.offset))
                        ),
                        key=f"{self.key}.rows",
                        markers=False,
                        page=self._continuation(loaded),
                    ),
                    fetch_size=self.page_size,
                    chrome=chrome,
                ),
            )
            if batch.items
            else self._hook(self.empty, total, name="empty")
        )
        return stack(
            title,
            *(self._hook(self.header, total, name="header") if self.header is not None else ()),
            *body,
            *bindings.footer(chrome),
            *(self._hook(self.footer, total, name="footer") if self.footer is not None else ()),
            *feedback,
        )


__all__ = ["SourceRankedList"]
