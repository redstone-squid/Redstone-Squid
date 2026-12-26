"""Ranked row projection and the state machine for materialized rankings."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from itertools import islice

from squid_ui.authoring.semantic import DocumentLike, LayoutNode, List, ListItem
from squid_ui.content.text import Text, TextLike, md
from squid_ui.factories import heading, paragraph, stack
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._actions import page_index
from squid_ui_widgets._content import ContentLike, normalize_content, require_key
from squid_ui_widgets.drivers import ComponentDriver, FormValues, MachineControls


@dataclass(frozen=True, slots=True)
class RankedEntry:
    """An already-ranked row for callers that do not need projection callbacks."""

    label: TextLike
    value: object
    key: str = ""


type Projector[EntryT] = str | Callable[[EntryT], object]


class RankedRows[EntryT]:
    """Project arbitrary entries into stable ranked display rows."""

    def __init__(
        self,
        label: Projector[EntryT] | None,
        value: Projector[EntryT] | None,
    ) -> None:
        self.label = label
        self.value = value

    @staticmethod
    def project(entry: EntryT, projector: Projector[EntryT]) -> object:
        """Apply a callback, mapping key, or attribute projector."""
        if callable(projector):
            return projector(entry)
        if isinstance(entry, Mapping):
            try:
                return entry[projector]
            except KeyError as error:
                message = f"ranked entry has no key {projector!r}"
                raise ValueError(message) from error
        try:
            return getattr(entry, projector)
        except AttributeError as error:
            message = f"ranked entry has no attribute {projector!r}"
            raise ValueError(message) from error

    def values(self, entry: RankedEntry | EntryT) -> tuple[object, object]:
        """Return the display label and value for one entry."""
        if isinstance(entry, RankedEntry):
            if self.label is not None or self.value is not None:
                message = "projectors cannot be combined with RankedEntry values"
                raise TypeError(message)
            return entry.label, entry.value
        if self.label is None or self.value is None:
            if isinstance(entry, tuple) and len(entry) == 2:
                return entry[0], entry[1]
            message = "ranking needs label and value projectors for non-tuple entries"
            raise TypeError(message)
        return self.project(entry, self.label), self.project(entry, self.value)

    def lines(self, entries: tuple[RankedEntry | EntryT, ...], offset: int) -> tuple[TextLike, ...]:
        """Format entries with ranks continuing after `offset`."""
        return tuple(
            md(t"{rank}. **{label}** — {value}")
            for rank, entry in enumerate(entries, offset + 1)
            for label, value in (self.values(entry),)
        )


@dataclass(frozen=True, slots=True)
class RankedListState:
    """Serializable zero-based page for :class:`RankedList`."""

    page: int = 0

    def __post_init__(self) -> None:
        if type(self.page) is not int or self.page < 0:
            message = "RankedListState.page must be a non-negative integer"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class RankedListView[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """The displayed ranking, for a `layout` that places it among other content.

    `total` counts the ranking after `top_n`. `rows` is the paged listing, or the empty
    content when there are no entries.
    """

    title: Text | None
    total: int
    rows: tuple[LayoutNode[RenderTargetT, ContextT], ...]

    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        """Place the title above the rows."""
        return stack(heading(self.title) if self.title is not None else None, *self.rows)


type RankedListLayout[RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = Callable[
    [RankedListView[RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]
]


class RankedList[EntryT, RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """Page a snapshot of entries in their supplied ranking order.

    Entries are not sorted. top_n caps the snapshot before paging, and page_size=None
    shows it all. Rows are numbered across the whole ranking, so the first row on page
    two of a ten-row page is `11.`. Pass `layout` to put content around the rows.
    """

    def __init__(
        self,
        entries: Iterable[RankedEntry | EntryT],
        *,
        key: str,
        label: Projector[EntryT] | None = None,
        value: Projector[EntryT] | None = None,
        title: TextLike | None = None,
        page_size: int | None = None,
        top_n: int | None = None,
        empty: ContentLike[RenderTargetT, ContextT] | None = None,
        initial_page: int = 0,
        layout: RankedListLayout[RenderTargetT, ContextT] | None = None,
    ) -> None:
        title = None if title is None else Text(title)
        self.key = require_key(key, name="RankedList.key")
        if page_size is not None and (type(page_size) is not int or page_size < 1):
            message = "RankedList.page_size must be a positive integer"
            raise ValueError(message)
        if top_n is not None and (type(top_n) is not int or top_n < 1):
            message = "RankedList.top_n must be a positive integer"
            raise ValueError(message)
        self.entries = tuple(islice(entries, top_n))
        self.rows = RankedRows(label, value)
        self.title = title
        self.page_size = page_size
        self.empty = None if empty is None else normalize_content(empty, name="RankedList.empty")
        self.layout = layout
        self._initial_state = RankedListState(initial_page)

    @property
    def initial_state(self) -> RankedListState:
        """Return the configured initial page."""
        return self._initial_state

    def build_component(
        self, *, initial: RankedListState | None = None
    ) -> ComponentDriver[RankedListState, RenderTargetT, ContextT]:
        """Build the in-memory shell for this ranking."""
        if initial is None:
            return ComponentDriver(self)
        return ComponentDriver(self, initial=initial)

    def transition(
        self,
        state: RankedListState,
        action: str,
        *,
        values: tuple[str, ...] = (),
        submitted: FormValues | None = None,
    ) -> RankedListState:
        """Store the page a pager asked for; the pager clamps it to the pages that exist."""
        del submitted
        if action == "page" and (page := page_index(values)) is not None:
            return RankedListState(page)
        return state

    def render(
        self, state: RankedListState, controls: MachineControls[RenderTargetT, ContextT]
    ) -> DocumentLike[RenderTargetT, ContextT]:
        """Render the ranking, leaving the page slice to the driver's pager."""
        lines = self.rows.lines(self.entries, 0)
        if not self.entries:
            rows = controls.content(self.empty) if self.empty is not None else (paragraph(controls.chrome.no_entries),)
        else:
            keys = [entry.key for entry in self.entries if isinstance(entry, RankedEntry) and entry.key]
            if len(keys) < len(self.entries):
                # Numbering only the keyless rows could repeat a key such as "1".
                keys = [str(index) for index in range(len(self.entries))]
            listing = List(
                tuple(ListItem(key, line) for key, line in zip(keys, lines, strict=True)),
                key=self.key if self.page_size is not None else f"{self.key}.rows",
                markers=False,
                page_size=self.page_size,
            )
            rows = (controls.paged(listing, "page", page=state.page) if self.page_size is not None else listing,)
        view = RankedListView(self.title, len(self.entries), rows)
        return self.layout(view) if self.layout is not None else view.render()


__all__ = ["RankedEntry", "RankedList", "RankedListLayout", "RankedListState", "RankedListView"]
