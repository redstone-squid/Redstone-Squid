"""Shared presentation and control bindings for source-backed pages."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import partial
from typing import cast

from squid_reactivity.operations import Failed, Pending
from squid_ui import nav, pages
from squid_ui.authoring.adaptations import Truncated
from squid_ui.authoring.semantic import Actions, Choice, List, ListItem, Note, Paragraph
from squid_ui.chrome import CHROME_CONTEXT, DEFAULT_CHROME, Chrome
from squid_ui.content.text import TextLike
from squid_ui.factories import action, actions, note
from squid_ui.interactions import ActionEvent, SubmitEvent
from squid_ui.layout import element_ref
from squid_ui.planning.pagination.navigation import (
    NAV_FACTORY_CONTEXT,
    NavFactory,
    NavigationContext,
    NavigationState,
    NavigationUnit,
    NavNode,
    fetch_size_button,
)
from squid_ui.runtime.definition import Component
from squid_ui.sources import BatchSource, Chronology, CountPrecision, LoadedBatch, SourceCapabilities, batch_footer
from squid_ui.target_types import RenderTarget
from squid_ui_widgets.browsing import BrowseSession, Movement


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
    key: str,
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
        key=key,
        has_previous=batch.has_previous,
        has_next=batch.has_next,
        backward=capabilities.backward,
        previous_label=previous_label,
        next_label=next_label,
        previous_key=f"{key}.previous",
        next_key=f"{key}.next",
        extent=extent,
        index=batch.position.offset // fetch_size if capabilities.fixed_groups else None,
        unit=NavigationUnit.GROUPS if capabilities.fixed_groups else NavigationUnit.ITEMS,
        visible_range=visible_range,
        total=total,
        count=capabilities.count,
        seek_key=f"{key}.seek",
        seek_label=chrome.jump_to_page,
        page_option=chrome.page_option,
    )


def step_labels(chrome: Chrome, chronology: Chronology | None) -> tuple[TextLike, TextLike]:
    """Labels for stepping toward the start and the end of a list."""
    return (chrome.previous, chrome.next) if chronology is None else chronology.step_labels(chrome)


class SourcePage[ItemT, RenderTargetT: RenderTarget, ContextT](Component[RenderTargetT, ContextT]):
    """Bind one browse session to page controls and retry feedback."""

    session: BrowseSession[ItemT]
    key: str
    title: TextLike | None
    copy: LoadingCopy
    chronology: Chronology | None = None

    @property
    def source(self) -> BatchSource[ItemT]:
        return self.session.source

    @property
    def page_size(self) -> int:
        return self.session.page_size

    async def refresh(self) -> None:
        self.session.move("refresh", revision=self.session.revision)
        if self.session.operation is not None:
            await self.session.operation

    def _bindings(self) -> SourceBindings[ItemT]:
        return SourceBindings(
            self.session,
            self.key,
            self.inject(CHROME_CONTEXT, DEFAULT_CHROME),
            self.inject(NAV_FACTORY_CONTEXT, nav.auto),
        )


@dataclass(frozen=True, slots=True)
class SourceBindings[ItemT]:
    """Capture a displayed revision for every control on a source page."""

    session: BrowseSession[ItemT]
    key: str
    chrome: Chrome
    inherited: NavFactory

    def footer(self) -> tuple[Note, ...]:
        """Report counts only when the pagination policy and source support them."""
        session = self.session
        if not session.pagination.footer or session.snapshot is None:
            return ()
        text = batch_footer(self.chrome, session.capabilities, session.snapshot.loaded, session.page_size)
        return (note(text),) if text is not None else ()

    def feedback(self, copy: LoadingCopy, *, quiet_refresh: bool = False) -> tuple[Note | Actions, ...]:
        """Give a new request priority over notices from the last accepted batch."""
        operation = self.session.operation
        status = None if operation is None else operation.status
        current = self.session.snapshot
        if isinstance(status, Failed):
            return (
                note(copy.failed or self.chrome.load_failed),
                actions(
                    action(
                        copy.retry or self.chrome.retry,
                        partial(self._retry, self.session.revision),
                        key=f"{self.key}.retry",
                    ),
                    key=f"{self.key}.retry-row",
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

    async def _retry(self, revision: int, _event: ActionEvent) -> None:
        self.session.retry(revision=revision)

    async def _resize(self, revision: int, _event: ActionEvent, fetch_size: int) -> None:
        self.session.resize(fetch_size, revision=revision)

    async def move(self, movement: Movement, revision: int, _event: ActionEvent) -> None:
        self.session.move(movement, revision=revision)

    async def _seek(self, revision: int, _event: ActionEvent, page: int) -> None:
        if revision == self.session.revision:
            self.session.go_to_page(page)

    async def _configure(self, revision: int, event: SubmitEvent) -> None:
        session = self.session
        if session.revision != revision:
            return
        size = cast(int, event.values.get("fetch_size", session.page_size))
        page = cast(int, event.values["page"])
        if page != session.page:
            session.go_to_page(page, size=size)
        elif size != session.page_size:
            session.resize(size)

    def continuation(
        self,
        chronology: Chronology | None = None,
        *,
        item_kind: type[ListItem] | type[Choice] = ListItem,
    ) -> pages.Continuation:
        session = self.session
        snapshot = session.snapshot
        assert snapshot is not None
        chrome = self.chrome
        factory = session.pagination.controls or self.inherited
        state = source_navigation_state(
            snapshot.loaded,
            session.capabilities,
            key=self.key,
            fetch_size=session.page_size,
            chrome=chrome,
            chronology=chronology,
        )
        adjustable = (
            session.pagination.adjustable
            and session.pagination.maximum != 1
            and not (state.count is CountPrecision.EXACT and state.total in (0, 1))
        )
        size = (
            fetch_size_button(
                self.key,
                session.page_size,
                partial(self._resize, session.revision),
                maximum=session.pagination.maximum,
                chrome=chrome,
            )
            if adjustable
            else None
        )
        context = NavigationContext(
            state,
            partial(self.move, "previous", session.revision),
            partial(self.move, "next", session.revision),
            partial(self._seek, session.revision) if session.numbered else None,
            chrome=chrome,
            fetch_size=size,
            on_configure=partial(self._configure, session.revision),
        )
        return pages.Continuation(
            initial=snapshot.part,
            anchor=element_ref(item_kind, snapshot.anchor) if snapshot.anchor else "",
            revision=session.revision,
            sequence=snapshot.sequence,
            displayed=session.displayed,
            controls=SourceControls(factory, context),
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
            return (Actions((size,), key=f"{source.key}.size-controls"),) if size else ()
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
