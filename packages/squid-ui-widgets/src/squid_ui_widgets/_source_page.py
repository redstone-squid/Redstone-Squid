"""Shared presentation and control bindings for source-backed pages."""

from collections.abc import Sequence
from dataclasses import KW_ONLY, dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING, cast

from squid_reactivity import computed, state
from squid_reactivity.operations import Failed, OperationExecution, OperationStatus, Pending
from squid_ui import pages
from squid_ui.authoring.adaptations import Truncated, Unbreakable
from squid_ui.authoring.semantic import Action, Actions, Choice, LayoutNode, List, ListItem, Note, Paragraph
from squid_ui.chrome import Chrome
from squid_ui.content.text import TextLike
from squid_ui.factories import ChildLike, action, actions, note, paginated
from squid_ui.factories._inputs import _children
from squid_ui.interactions import ActionEvent, ChoiceEvent, PressHandler, SubmitEvent
from squid_ui.layout import ElementRef
from squid_ui.planning.pagination.navigation import (
    NAVIGATION_MODE,
    NavFactory,
    NavigationContext,
    NavigationState,
    NavigationUnit,
    NavNode,
    fetch_size_button,
)
from squid_ui.runtime.definition import Component
from squid_ui.sources import Chronology, CountPrecision, LoadedBatch, SourceCapabilities, batch_footer
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._content import ContentLike, normalize_content

if TYPE_CHECKING:
    from squid_ui_widgets.browsing import BrowseSession, BrowseSnapshot


@dataclass(frozen=True, slots=True)
class LoadingCopy:
    """Override individual messages from the host's Chrome for one collection."""

    loading: TextLike | None = None
    failed: TextLike | None = None
    retry: TextLike | None = None
    removed: TextLike | None = None
    end: TextLike | None = None


DEFAULT_LOADING_COPY = LoadingCopy()


class PageOverflow(StrEnum):
    """What a page of source items does when it cannot fit.

    A page always shows its whole batch when it can, continuing in further messages
    when the root allows more than one. This choice applies only after that fails.
    """

    SPLIT = "split"
    """Show the page in parts, each footed as part of a page too big to fit."""
    SHORTEN = "shorten"
    """Shorten the longest items until the page fits."""

    KEEP = "keep"
    """Keep the whole page together, allowing only authored compact representations."""

    def listing(self, items: List, *, fetch_size: int, chrome: Chrome) -> List | Truncated:
        """Keep one batch's items together as one page, with this fallback."""
        if self is PageOverflow.KEEP:
            return replace(items, group_size=fetch_size)
        if self is PageOverflow.SHORTEN:
            return replace(items, group_size=fetch_size).truncate()
        return replace(items, group_size=fetch_size, split_footer=chrome.split_page_footer)


def source_navigation_state[ItemT](
    loaded: LoadedBatch[ItemT],
    capabilities: SourceCapabilities,
    *,
    fetch_size: int,
    chrome: Chrome,
    chronology: Chronology | None = None,
) -> NavigationState:
    """Build navigation facts for an addressable source batch before layout establishes its parts.

    An exact jumpable source stays navigable on its last page so the jump control can
    still take the reader elsewhere. The buttons say Previous and Next unless `chronology`
    says how the items are sorted in time.
    """
    batch = loaded.batch
    extent = capabilities.group_count(batch, fetch_size) if capabilities.jumpable else None
    total = batch.item_count if capabilities.count is not CountPrecision.NONE else None
    previous_label, next_label = step_labels(chrome, chronology)
    visible_range = (
        (batch.position.offset + 1, batch.position.offset + len(batch.items))
        if capabilities.offsets and batch.items
        else None
    )
    return NavigationState(
        has_previous=batch.has_previous,
        has_next=batch.has_next,
        backward=capabilities.backward,
        previous_label=previous_label,
        next_label=next_label,
        extent=extent,
        index=batch.position.offset // fetch_size if capabilities.fixed_groups else None,
        unit=NavigationUnit.GROUPS if capabilities.fixed_groups else NavigationUnit.ITEMS,
        visible_range=visible_range,
        total=total,
        count=capabilities.count,
        seek_label=chrome.jump_to_page,
        page_option=chrome.page_option,
    )


def step_labels(chrome: Chrome, chronology: Chronology | None) -> tuple[TextLike, TextLike]:
    """Labels for stepping toward the start and the end of a list."""
    return (chrome.previous, chrome.next) if chronology is None else chronology.step_labels(chrome)


class SourcePage[ItemT, RenderTargetT: RenderTarget, ContextT](Component[RenderTargetT, ContextT]):
    """Bind one browse session to page controls and retry feedback."""

    _: KW_ONLY
    key: str
    title: TextLike | None = None
    copy: LoadingCopy = DEFAULT_LOADING_COPY
    chronology: Chronology | None = None
    empty: ContentLike[RenderTargetT, ContextT] | None = None

    session: BrowseSession[ItemT] = state(opaque=True)
    """Set by the subclass, which stays with the session it starts with."""

    @computed
    def empty_content(self) -> tuple[LayoutNode[RenderTargetT, ContextT], ...] | None:
        """What to show in place of an empty batch, if anything was given."""
        return None if self.empty is None else normalize_content(self.empty, name=f"{type(self).__name__}.empty")

    @property
    def page_size(self) -> int:
        return self.session.page_size

    async def refresh(self) -> None:
        self.session.refresh()
        if self.session.operation is not None:
            await self.session.operation


@dataclass(frozen=True, slots=True, kw_only=True)
class BrowseControls[ItemT]:
    """Navigation for one displayed batch. Build with BrowseSession.controls during render."""

    session: BrowseSession[ItemT]
    key: str
    chrome: Chrome
    revision: int
    snapshot: BrowseSnapshot[ItemT] | None
    focused_item: ItemT | None
    capabilities: SourceCapabilities
    page_size: int
    displayed: pages.ReadingPosition
    can_step_back: bool
    can_step_forward: bool
    _operation: OperationExecution[None, None] | None
    _status: OperationStatus[None, None] | None
    _factory: NavFactory
    _chronology: Chronology | None

    @property
    def current(self) -> bool:
        """Whether the session still shows this revision and the same rows.

        Rows are compared by key, since live rows may be new objects on every read.
        """
        if self.revision != self.session.revision:
            return False
        shown, now = self.snapshot, self.session.snapshot
        if shown is None or now is None:
            return shown is now
        return shown.focus == now.focus and shown.loaded.keys == now.loaded.keys

    @property
    def loaded(self) -> LoadedBatch[ItemT] | None:
        return self.snapshot.loaded if self.snapshot is not None else None

    @property
    def items(self) -> tuple[ItemT, ...]:
        """Items on the displayed page, empty until the first successful load."""
        snapshot = self.snapshot
        return snapshot.loaded.batch.items if snapshot is not None else ()

    def open(self, key: str) -> PressHandler:
        """Bind an overview row to the item it shows."""

        async def open_item(_event: ActionEvent) -> None:
            if self.current:
                self.session.open(key)

        return open_item

    async def choose(self, event: ChoiceEvent) -> None:
        """Open a single item from a menu."""
        if self.current and len(event.selected) == 1:
            self.session.open(event.selected[0])

    async def back(self, _event: ActionEvent, *, refresh: bool = False) -> None:
        """Reveal the focused item in the overview and optionally reload that batch."""
        if self.current and self.snapshot is not None and self.snapshot.focus is not None:
            self.session.back()
            if refresh:
                self.session.refresh()

    async def previous_item(self, _event: ActionEvent) -> None:
        if self.current:
            self.session.step(-1)

    async def next_item(self, _event: ActionEvent) -> None:
        if self.current:
            self.session.step(1)

    def item_steps(self) -> tuple[Action, ...]:
        """Keep both directions in place when at least one neighbour exists."""
        if self.snapshot is None or self.snapshot.focus is None:
            return ()
        batch = self.snapshot.loaded.batch
        if len(batch.items) <= 1 and not (batch.has_previous or batch.has_next):
            return ()
        previous, following = step_labels(self.chrome, self._chronology)
        return (
            action(
                previous,
                self.previous_item,
                key="item-previous",
                available=self.can_step_back,
                mode=NAVIGATION_MODE,
            ),
            action(
                following,
                self.next_item,
                key="item-next",
                available=self.can_step_forward,
                mode=NAVIGATION_MODE,
            ),
        )

    def paginated[RenderTargetT: RenderTarget, ContextT](
        self,
        *rows: ChildLike[RenderTargetT, ContextT],
        empty: ChildLike[RenderTargetT, ContextT] = None,
    ) -> LayoutNode[RenderTargetT, ContextT] | None:
        """Page rows you drew yourself, such as rows with their own buttons, like a Browser list.

        Each row stays whole. The navigation row shows the page position and follows the session.
        Returns `empty` when the batch has no rows, and `None` until the first batch loads, when
        `feedback()` shows progress.
        """
        if self.loaded is None:
            return None
        children = _children(rows)
        if not children:
            return next(iter(_children((empty,), parameter="empty")), None)
        return paginated(*map(Unbreakable, children), key=self.key, title="", page=self.continuation())

    def footer(self) -> tuple[Note, ...]:
        """Report counts only when the pagination policy and source support them."""
        if not self.session.pagination.footer or self.snapshot is None:
            return ()
        text = batch_footer(self.chrome, self.capabilities, self.snapshot.loaded, self.page_size)
        return (note(text),) if text is not None else ()

    def feedback(
        self, copy: LoadingCopy = DEFAULT_LOADING_COPY, *, quiet_refresh: bool = False
    ) -> tuple[Note | Actions, ...]:
        """Give a new request priority over notices from the last accepted batch."""
        status = self._status
        current = self.snapshot
        if isinstance(status, Failed):
            return (
                note(copy.failed or self.chrome.load_failed),
                actions(
                    action(
                        copy.retry or self.chrome.retry,
                        self.retry,
                    ),
                    overflow="menu",
                ),
            )
        if current is None:
            return (note(copy.loading or self.chrome.loading),)
        if isinstance(status, Pending):
            return () if quiet_refresh else (note(copy.loading or self.chrome.loading),)
        if current.notice == "removed":
            return (note(copy.removed or self.chrome.entry_removed),)
        if current.notice == "end":
            return (note(copy.end or self.chrome.end_of_entries),)
        return ()

    async def retry(self, _event: ActionEvent) -> None:
        """Retry only the request that failed on this display."""
        if (
            self.current
            and isinstance(self._status, Failed)
            and self._operation is not None
            and self._operation is self.session.operation
        ):
            self.session.retry()

    async def _resize(self, _event: ActionEvent, fetch_size: int) -> None:
        if self.current:
            self.session.resize(fetch_size)

    async def previous(self, _event: ActionEvent) -> None:
        if self.current:
            self.session.previous()

    async def next(self, _event: ActionEvent) -> None:
        if self.current:
            self.session.next()

    async def _seek(self, _event: ActionEvent, page: int) -> None:
        if self.current:
            self.session.go_to_page(page)

    async def _configure(self, event: SubmitEvent) -> None:
        session = self.session
        if not self.current:
            return
        size = cast(int, event.values.get("fetch_size", session.page_size))
        page = cast(int, event.values["page"])
        if page != session.page:
            session.go_to_page(page, size=size)
        elif size != session.page_size:
            session.resize(size)

    def continuation(
        self,
        *,
        item_kind: type[ListItem] | type[Choice] = ListItem,
    ) -> pages.Continuation:
        session = self.session
        snapshot = self.snapshot
        assert snapshot is not None
        chrome = self.chrome
        state = source_navigation_state(
            snapshot.loaded,
            self.capabilities,
            fetch_size=self.page_size,
            chrome=chrome,
            chronology=self._chronology,
        )
        adjustable = (
            session.pagination.adjustable
            and session.pagination.maximum != 1
            and not (state.count is CountPrecision.EXACT and state.total in (0, 1))
        )
        size = (
            fetch_size_button(
                self.page_size,
                self._resize,
                maximum=session.pagination.maximum,
                chrome=chrome,
            )
            if adjustable
            else None
        )
        context = NavigationContext(
            state,
            self.previous,
            self.next,
            self._seek if self.capabilities.jumpable else None,
            chrome=chrome,
            fetch_size=size,
            on_configure=self._configure,
        )
        return pages.Continuation(
            initial=snapshot.part,
            anchor=ElementRef(item_kind, snapshot.anchor) if snapshot.anchor else "",
            revision=self.revision,
            sequence=snapshot.sequence,
            displayed=self.displayed,
            controls=SourceControls(self._factory, context),
        )


@dataclass(frozen=True, slots=True)
class SourceControls:
    factory: NavFactory
    source: NavigationContext

    def __call__(self, part: NavigationContext) -> Sequence[NavNode]:
        source = self.source
        if not (
            part.has_next or part.has_previous or source.has_previous or source.has_next or (source.extent or 0) > 1
        ):
            size = source.fetch_size
            return (Actions((size,), key=None),) if size else ()
        state = replace(
            source.state,
            has_previous=part.has_previous or source.has_previous,
            has_next=part.has_next or source.has_next,
            backward=source.state.backward or part.has_previous or part.has_next,
        )
        indicator = (
            (part.index + 1, part.extent)
            if part.index is not None and part.extent is not None and part.extent > 1
            else None
        )
        context = replace(source, state=state, part=indicator)
        controls = context.render(self.factory)
        if indicator and (source.extent is None or not context.shows_position(controls)):
            return (Paragraph(source.chrome.split_page_footer(*indicator), key="part"), *controls)
        return controls
