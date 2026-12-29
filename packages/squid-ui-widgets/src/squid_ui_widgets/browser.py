"""Present a browsing session as an overview or focused detail."""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from functools import partial
from typing import override

import squid_ui as ui
from squid_reactivity import untracked
from squid_reactivity.resources import PendingMode, resource
from squid_ui import nav, pages
from squid_ui.authoring.semantic import Action, Boundary, Contextual, ControlOverflow, DocumentLike, Heading, LayoutNode
from squid_ui.content.emoji import EmojiLike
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
from squid_ui.interactions import ChoiceEvent, PressEvent, PressHandler
from squid_ui.planning.pagination.navigation import NAVIGATION_MODE
from squid_ui.sources import (
    BatchSource,
    Chronology,
    ListSource,
    LoadedBatch,
)
from squid_ui.target_types import RenderTarget, Structure
from squid_ui_widgets import navigation
from squid_ui_widgets._content import ContentLike, normalize_content, require_key
from squid_ui_widgets._source_page import (
    DEFAULT_LOADING_COPY,
    BrowseControls,
    LoadingCopy,
    PageOverflow,
    SourcePage,
    step_labels,
)
from squid_ui_widgets.browsing import BrowseSession, LiveRows

type BrowserDetail[ItemT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = Callable[
    [ItemT], ContentLike[RenderTargetT, ContextT]
]
type BrowserLayout[ItemT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = Callable[
    [BrowserView[ItemT, RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]
]


class Browser[ItemT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object](
    SourcePage[ItemT, RenderTargetT, ContextT]
):
    """Browse a batch source and open one item's detail content.

    The list shows a bullet per item, an item picker, then navigation. An empty
    batch shows `empty` in place of the bullets and picker. Opening an item replaces
    the list with its detail. The row below starts with Previous and Next when there
    are other items, followed by Back. Pass `layout` to arrange the parts of a
    `BrowserView` yourself.

    Under a provided `navigation.current`, opening an item records a Back step and the
    screen places Back. Otherwise Back returns to the list; set `refresh_on_back` to
    reload it. For time-sorted lists, `chronology` labels page and item steps Newer
    and Older. Each batch is one page; `overflow` says what a page that cannot fit
    does. With `PageOverflow.KEEP`, each picker label doubles as the compact form of
    its row, so shortening summaries preserves every choice. `emoji` marks an item's
    picker option. Use pages.numbered for
    direct jumps, or pages.windows to follow source links.

    The session owns navigation and focus. The detail factory runs through an atomic
    resource and must be safe to retry. A refresh rebuilds static detail content.
    Details containing a child component keep it, and its state, while the same item
    stays open; the component renders its own fresh data.

    Pass a function as `source` to list rows from reactive state or a resource. The
    Browser follows them, so the page, opened item and Back steps survive a reload.
    """

    rows = ui.ref()
    """The row of each item, by its identity."""

    def __init__(
        self,
        source: BatchSource[ItemT] | BrowseSession[ItemT] | Sequence[ItemT] | LiveRows[ItemT],
        *,
        key: str = "browser",
        identity: Callable[[ItemT], str] | None = None,
        label: Callable[[ItemT], TextLike],
        detail: BrowserDetail[ItemT, RenderTargetT, ContextT],
        summary: Callable[[ItemT], TextLike] | None = None,
        emoji: Callable[[ItemT], EmojiLike | None] | None = None,
        layout: BrowserLayout[ItemT, RenderTargetT, ContextT] | None = None,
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
        self.emoji = emoji
        self.layout = layout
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
        _revision, _source = self.session.revision, self.session.source
        return content

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        ui.provide(nav.current, self.session)
        outer = ui.use(navigation.scope, default=())
        if (focus := self.session.focus) is not None:
            opened = navigation.Selection(self, focus, lambda: self.session.focus)
            ui.provide(navigation.scope, (*outer, opened))
        view = BrowserView(
            self,
            self.session.controls(key=self.key, chronology=self.chronology),
            ui.use(navigation.current, default=None),
            outer,
        )
        return self.layout(view) if self.layout is not None else view.render()


@dataclass(frozen=True, slots=True)
class BrowserView[ItemT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """One render of a Browser: its list or opened item, and the controls to place.

    Build controls through the view so opening an item records its Back step.
    """

    browser: Browser[ItemT, RenderTargetT, ContextT]
    controls: BrowseControls[ItemT]
    _navigation: navigation.Navigation | None
    _scope: navigation.Scope

    @property
    def opened(self) -> ItemT | None:
        """The open item, or `None` while the list shows."""
        return self.controls.focused_item if self.controls.loaded is not None else None

    @property
    def loaded(self) -> LoadedBatch[ItemT] | None:
        return self.controls.loaded

    def heading(self) -> Heading | None:
        return heading(self.browser.title) if self.browser.title is not None else None

    def detail(self) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        """The open item's content."""
        value = self.browser.detail_content.value
        assert value is not None
        return normalize_content(value, name="Browser.detail")

    def rows(self) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        """The list's bullets and item picker, or `empty`, then the count footer."""
        browser, controls, loaded = self.browser, self.controls, self.controls.loaded
        assert loaded is not None
        items = loaded.batch.items
        if not items:
            empty = browser.empty if browser.empty is not None else (paragraph(controls.chrome.no_entries),)
            return *empty, *controls.footer()
        labels = tuple(browser.label(item) for item in items)
        compact = browser.overflow is PageOverflow.KEEP and browser.summary is not None
        listing = browser.overflow.listing(
            bullets(
                *(
                    bullet(
                        browser.summary(item) if browser.summary is not None else label,
                        key=key,
                        fallbacks=(label,) if compact else (),
                        ref=browser.rows[key],
                    )
                    for key, item, label in zip(loaded.keys, items, labels, strict=True)
                ),
                key=f"{browser.key}.items",
                page=controls.continuation(),
            ),
            fetch_size=browser.page_size,
            chrome=controls.chrome,
        )
        picker = choices(
            *(
                choice(label, key=key, emoji=browser.emoji(item) if browser.emoji is not None else None)
                for key, item, label in zip(loaded.keys, items, labels, strict=True)
            ),
            key=f"{browser.key}.open",
            on_change=ui.command(self.choose, mode=NAVIGATION_MODE),
            minimum=1,
            maximum=1,
        ).windowed(listing)
        return picker, *controls.footer()

    async def choose(self, event: ChoiceEvent) -> None:
        """Open the item chosen from a menu."""
        if self.controls.current:
            await self.controls.choose(event)
            self._entered()

    def open(self, key: str) -> PressHandler:
        """Bind a custom row to the item it shows."""
        opening = self.controls.open(key)

        async def open_item(event: PressEvent) -> None:
            if self.controls.current:
                await opening(event)
                self._entered()

        return open_item

    def steps(self) -> tuple[Action, ...]:
        """Previous and Next, kept in place when at least one neighbour exists."""
        controls = self.controls
        if not controls.item_steps():
            return ()
        previous, following = step_labels(controls.chrome, self.browser.chronology)
        key = self.browser.key
        return (
            action(
                previous,
                self._step(controls.previous_item),
                key=f"{key}.item-previous",
                available=controls.can_step_back,
                mode=NAVIGATION_MODE,
            ),
            action(
                following,
                self._step(controls.next_item),
                key=f"{key}.item-next",
                available=controls.can_step_forward,
                mode=NAVIGATION_MODE,
            ),
        )

    def back(self) -> Action | None:
        """Back to the list, or `None` when the screen's navigation places Back."""
        if self._navigation is not None:
            return None
        return action(
            self.controls.chrome.back,
            partial(self.controls.back, refresh=self.browser.refresh_on_back),
            key=f"{self.browser.key}.back",
            mode=NAVIGATION_MODE,
        )

    def feedback(self) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        """Loading, failure and removal notices, quiet while refreshing a shown batch."""
        return self.controls.feedback(self.browser.copy, quiet_refresh=True)

    def render(self) -> LayoutNode[RenderTargetT, ContextT]:
        """The default arrangement: heading, then the list or the open item and its row."""
        if self.loaded is None:
            content: tuple[LayoutNode[RenderTargetT, ContextT], ...] = ()
        elif self.opened is not None:
            content = (
                *self.detail(),
                build_actions(
                    *self.steps(),
                    self.back(),
                    key=f"{self.browser.key}.detail-navigation",
                    overflow=ControlOverflow.WRAP,
                ),
            )
        else:
            content = self.rows()
        return stack(self.heading(), *content, *self.feedback())

    def _step(self, move: PressHandler) -> PressHandler:
        async def step(event: PressEvent) -> None:
            if self.controls.current:
                await move(event)
                # The item changed, so anything opened inside the previous one is gone.
                self._entered()

        return step

    def _entered(self) -> None:
        session, browser = self.browser.session, self.browser
        if self._navigation is None or session.focus is None:
            return

        def close() -> None:
            session.back()
            if browser.refresh_on_back:
                session.refresh()

        self._navigation.enter(browser, scope=self._scope, is_open=lambda: session.focus is not None, close=close)


__all__ = ["Browser", "BrowserDetail", "BrowserLayout", "BrowserView"]
