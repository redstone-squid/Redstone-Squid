"""An explicitly asynchronous ranking component backed by a batch source."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast, override

import squid_ui as ui
from squid_ui import nav, pages
from squid_ui.authoring.semantic import DocumentLike, LayoutNode, List, ListItem
from squid_ui.content.text import Text, TextLike
from squid_ui.factories import heading, paragraph, stack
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
    BrowseControls,
    LoadingCopy,
    PageOverflow,
    SourcePage,
)
from squid_ui_widgets.browsing import BrowseSession
from squid_ui_widgets.ranked import Projector, RankedEntry, RankedRows


@dataclass(frozen=True, slots=True)
class SourceRankedListView[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """The loaded ranking, for a `layout` that places it among other content.

    `total` is None while loading or when the source does not count its entries. `rows` is
    empty while loading. `controls` builds the session's footer, feedback and page steps.
    """

    title: TextLike | None
    total: int | None
    rows: tuple[LayoutNode[RenderTargetT, ContextT], ...]
    controls: BrowseControls[RankedEntry | Any]
    copy: LoadingCopy

    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        """Place the title, rows, count footer, then loading or error feedback."""
        return stack(
            heading(self.title) if self.title is not None else None,
            *self.rows,
            *(self.controls.footer() if self.controls.loaded is not None else ()),
            *self.controls.feedback(self.copy),
        )


type SourceRankedListLayout[RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = Callable[
    [SourceRankedListView[RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]
]


def _identity[EntryT](entry: RankedEntry | EntryT, projector: Projector[EntryT]) -> str:
    if isinstance(entry, RankedEntry) and entry.key:
        return entry.key
    # A keyless RankedEntry goes through the projector like any other entry.
    return str(RankedRows.project(cast(EntryT, entry), projector))


class SourceRankedList[EntryT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object](
    SourcePage[RankedEntry | EntryT, RenderTargetT, ContextT]
):
    """Render source-ordered ranking batches, retaining the last page during reloads.

    `identity` names each entry, except a RankedEntry that has its own key.
    The source's absolute offset determines row numbers. Each batch is one page. Use an
    adjustable pagination policy to let readers change the page size. Pass `layout` to put
    content around the rows.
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
        empty: ContentLike[RenderTargetT, ContextT] | None = None,
        initial_position: Position = ORIGIN,
        overflow: PageOverflow = PageOverflow.SPLIT,
        copy: LoadingCopy = DEFAULT_LOADING_COPY,
        layout: SourceRankedListLayout[RenderTargetT, ContextT] | None = None,
    ) -> None:
        title = None if title is None else Text(title)
        self.key = require_key(key, name="SourceRankedList.key")
        self.rows = RankedRows(label, value)
        self.title = title
        self.empty = None if empty is None else normalize_content(empty, name="SourceRankedList.empty")
        self.session = BrowseSession(
            source,
            pagination=pagination,
            identity=lambda entry: _identity(entry, identity),
            initial_position=initial_position,
        )
        self.overflow = overflow
        self.copy = copy
        self.layout = layout

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        """Render ready, pending, or failed ranking state."""
        ui.provide(nav.current, self.session)
        controls = self.session.controls(key=self.key, chronology=self.chronology)
        loaded = controls.loaded
        total: int | None = None
        rows: tuple[LayoutNode[RenderTargetT, ContextT], ...] = ()
        if loaded is not None:
            batch = loaded.batch
            if self.source.capabilities.count is not CountPrecision.NONE:
                total = batch.item_count
            if batch.items:
                listing = List(
                    tuple(
                        ListItem(key, line)
                        for key, line in zip(
                            loaded.keys, self.rows.lines(batch.items, batch.position.offset), strict=True
                        )
                    ),
                    key=f"{self.key}.rows",
                    markers=False,
                    page=controls.continuation(),
                )
                rows = (self.overflow.listing(listing, fetch_size=self.page_size, chrome=controls.chrome),)
            else:
                rows = self.empty if self.empty is not None else (paragraph(controls.chrome.no_entries),)
        view = SourceRankedListView(self.title, total, rows, controls, self.copy)
        return self.layout(view) if self.layout is not None else view.render()


__all__ = ["SourceRankedList", "SourceRankedListLayout", "SourceRankedListView"]
