"""Search-then-pick interaction for non-platform domain entities."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import partial
from typing import Any, override

import squid_ui as ui
from squid_reactivity import state
from squid_ui import nav, pages
from squid_ui.authoring.semantic import Actions, Choice, DocumentLike, FormTrigger, LayoutNode, Tone
from squid_ui.chrome import Chrome
from squid_ui.content.text import TextLike
from squid_ui.factories import (
    ChildLike,
    action,
    action_row,
    choice,
    choices,
    form_trigger,
    heading,
    note,
    paginated,
    paragraph,
    stack,
)
from squid_ui.interactions import ActionEvent, SubmitEvent
from squid_ui.interactions.forms import FormSpec, TextField
from squid_ui.planning.pagination.navigation import NavFactory, NavigationContext, NavNode
from squid_ui.runtime.definition import Component
from squid_ui.sources import BatchSource
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._content import require_key
from squid_ui_widgets._source_page import DEFAULT_LOADING_COPY, BrowseControls, LoadingCopy
from squid_ui_widgets.browsing import BrowseSession
from squid_ui_widgets.selection import Selection, SelectionControls, SelectionHandler

type SearchProvider[ItemT] = Callable[[str], BatchSource[ItemT]]
type SearchPickHandler[ItemT, ContextT = object] = SelectionHandler[ItemT, ContextT]
type SearchPickerLayout[ItemT, ContextT = object] = Callable[
    [SearchPickerView[ItemT, ContextT]], DocumentLike[RenderTarget, ContextT]
]


class SearchPicker[ItemT, ContextT = object](Component[RenderTarget, ContextT]):
    """Search a batch source and retain picked items across query changes.

    With maximum=1 a new pick replaces the previous one. Higher limits allow
    selecting several visible results at once and accumulating picks across pages.
    Pick callbacks run after local state changes. The host owns durable persistence.
    Pass `initial_source` to show results before the first query. Clearing a query
    searches for the empty string. With `retain=False`, each submission calls
    `on_pick` without adding rows for past results. Pass `layout` to arrange the
    parts of a `SearchPickerView` yourself. While the results span several pages,
    the search button sits in their page navigation row instead of its own.
    """

    query: str | None = state(None)
    replacing: str | None = state(None)
    """The pick being swapped out of a fixed-size set."""
    session: BrowseSession[ItemT] | None = state(None, opaque=True)

    def __init__(
        self,
        search: SearchProvider[ItemT],
        *,
        key: str = "lookup",
        identity: Callable[[ItemT], str],
        label: Callable[[ItemT], TextLike],
        description: Callable[[ItemT], TextLike | None] | None = None,
        minimum: int = 0,
        maximum: int = 1,
        picked: Sequence[ItemT] = (),
        on_pick: SearchPickHandler[ItemT, ContextT],
        retain: bool = True,
        pagination: pages.Pagination | None = None,
        initial_source: BatchSource[ItemT] | None = None,
        copy: LoadingCopy = DEFAULT_LOADING_COPY,
        layout: SearchPickerLayout[ItemT, ContextT] | None = None,
        search_label: TextLike | None = None,
        placeholder: TextLike | None = None,
    ) -> None:
        self.key = require_key(key, name="SearchPicker.key")
        if not retain and minimum > 1:
            msg = "an independent search submission must allow a single result on the last page"
            raise ValueError(msg)
        self.selection = Selection(
            identity=identity, picked=picked, minimum=minimum, maximum=maximum, on_change=self._changed, retain=retain
        )
        self.search = search
        self.identity = identity
        self.label = label
        self.description = description
        self.on_pick = on_pick
        pagination = pagination or pages.auto()
        # Sessions take their page controls from `nav.factory`, which render points at
        # `controls` with the search button added.
        self.controls = pagination.controls
        self.pagination = replace(pagination, controls=None)
        self.copy = copy
        self.layout = layout
        self.search_label = search_label
        self.placeholder = placeholder
        if initial_source is not None:
            self.session = BrowseSession(initial_source, identity=identity, pagination=self.pagination)

    @property
    def picked(self) -> tuple[ItemT, ...]:
        return self.selection.picked

    async def _changed(self, event: ActionEvent[ContextT], items: tuple[ItemT, ...]) -> None:
        self.replacing = None
        await self.on_pick(event, items)

    @property
    def full(self) -> bool:
        """Whether a multi-pick selection is at its maximum and no swap is in progress."""
        return 1 < self.selection.maximum == len(self.picked) and self.replacing is None

    def search_form(self, chrome: Chrome) -> FormTrigger[ContextT] | None:
        """The search form, prefilled with the last query, or `None` while the selection is full."""
        if self.full:
            return None
        label = self.search_label or chrome.search
        query = self.query
        field = (
            TextField(key="query", label=label, default=query, required=False)
            if query
            else TextField(key="query", label=label)
        )
        return form_trigger(
            label, FormSpec[ContextT](label, (field,)), key=f"{self.key}.search", on_submit=self._search
        )

    async def _search(self, event: SubmitEvent[ContextT]) -> None:
        query = str(event.values.get("query") or "").strip()
        source = self.search(query)
        self.query = query
        if self.session is None:
            self.session = BrowseSession(source, identity=self.identity, pagination=self.pagination)
        else:
            self.session.reset(source)

    @override
    def render(self) -> DocumentLike[RenderTarget, ContextT]:
        session = self.session
        chrome = ui.use(ui.chrome.current, default=ui.chrome.default)
        search = self.search_form(chrome)
        snapshot = session.snapshot if session is not None else None
        batch = snapshot.loaded.batch if snapshot is not None else None
        # An empty batch draws no page navigation, even if its source still offers another page.
        paged = batch is not None and bool(batch.items) and (batch.has_previous or batch.has_next)
        base = self.controls or ui.use(nav.factory, default=nav.auto)
        ui.provide(nav.factory, partial(_beside_steps, base, search) if paged and search is not None else base)
        bindings = session.controls(key=self.key) if session is not None else None
        if bindings is not None:
            ui.provide(nav.current, bindings.session)
        loaded = bindings.loaded if bindings is not None else None

        def revision() -> tuple[bool, str | None]:
            # Turning a split page keeps the loaded batch. A new search or refresh replaces it.
            current = self.session.snapshot if self.session is not None else None
            return (current.loaded if current is not None else None) is loaded, self.replacing

        view = SearchPickerView(
            self,
            bindings,
            self.selection.controls(loaded if loaded is not None else (), revision=revision),
            chrome,
            None if paged else search,
        )
        return self.layout(view) if self.layout is not None else view.render()


@dataclass(frozen=True, slots=True)
class SearchPickerView[ItemT, ContextT = object]:
    """One render of a SearchPicker: its query, picks and results, and the controls to place."""

    picker: SearchPicker[ItemT, ContextT]
    browse: BrowseControls[ItemT] | None
    selection: SelectionControls[ItemT, ContextT]
    chrome: Chrome
    search_form: FormTrigger[ContextT] | None
    """The search form when it is not already in the page navigation row."""

    @property
    def query(self) -> str | None:
        """The last submitted query, or `None` before the first search."""
        return self.picker.query

    @property
    def complete(self) -> bool:
        """Whether no query has narrowed the results and every result fits on one page."""
        loaded = self.browse.loaded if self.browse is not None else None
        if self.picker.query or loaded is None:
            return False
        return not loaded.batch.has_previous and not loaded.batch.has_next

    @property
    def full(self) -> bool:
        """Whether a multi-pick selection is at its maximum and no swap is in progress."""
        return self.picker.full

    def picks(self) -> tuple[LayoutNode[RenderTarget, ContextT], ...]:
        """One row per pick, with Remove, or Edit and Cancel for a fixed-size set."""
        # A fixed-size set must allow a swap without publishing a partial selection.
        picker, controls, chrome = self.picker, self.selection, self.chrome
        nodes: list[LayoutNode[RenderTarget, ContextT]] = []
        picked = picker.picked
        for identity, item in zip(picker.selection.keys, picked, strict=True):
            if picker.replacing is not None:
                if picker.replacing != identity:
                    continue
                control = action(chrome.cancel, partial(self._swap, None), key=f"{picker.key}.cancel.{identity}")
            elif picker.selection.minimum == picker.selection.maximum:
                control = (
                    action(chrome.edit, partial(self._swap, identity), key=f"{picker.key}.edit.{identity}")
                    if picker.selection.maximum > 1 and len(picked) == picker.selection.maximum
                    else None
                )
            else:
                control = action(
                    chrome.remove,
                    controls.remove(identity),
                    key=f"{picker.key}.remove.{identity}",
                    tone=Tone.DANGER,
                    available=len(picked) > picker.selection.minimum,
                )
            row = action_row(control, key=f"{picker.key}.picked-row.{identity}")
            description = picker.description(item) if picker.description is not None else None
            nodes.append(
                stack(
                    paragraph(picker.label(item)),
                    note(description) if description else None,
                    row.optional() if control is not None and not control.available else row,
                    key=f"{picker.key}.picked.{identity}",
                ).unbreakable()
            )
        return (paginated(*nodes, key=f"{picker.key}.picked"),) if len(nodes) > 1 else tuple(nodes)

    def results(self) -> tuple[ChildLike[RenderTarget, ContextT], ...]:
        """The loaded batch as a pick menu, then its page navigation."""
        picker, bindings, controls = self.picker, self.browse, self.selection
        if self.full or bindings is None or bindings.loaded is None:
            return ()
        entries = tuple(
            choice(
                picker.label(item),
                key=key,
                description=picker.description(item) if picker.description is not None else None,
            )
            for key, item in controls.visible.items()
        )
        menu = (
            choices(
                *entries,
                key=f"{picker.key}.results",
                on_change=controls.add if picker.replacing is None else controls.replace(picker.replacing),
                minimum=1,
                maximum=min(len(entries), max(1, picker.selection.maximum - len(picker.picked))),
                placeholder=picker.placeholder,
            ).windowed(continuation=bindings.continuation(item_kind=Choice))
            if entries
            else note(bindings.chrome.no_results)
        )
        return menu, *bindings.footer()

    def feedback(self) -> tuple[LayoutNode[RenderTarget, ContextT], ...]:
        """Loading and failure notices for the current search."""
        if self.full or self.browse is None:
            return ()
        return self.browse.feedback(self.picker.copy)

    async def _swap(self, identity: str | None, _event: ActionEvent[ContextT]) -> None:
        if self.selection.current and (identity is None or identity in self.picker.selection.keys):
            self.picker.replacing = identity

    def render(self) -> LayoutNode[RenderTarget, ContextT]:
        """The default arrangement: a Search heading, picks, the search form, then results."""
        return stack(
            heading(self.chrome.search) if not self.full else None,
            *self.picks(),
            self.search_form,
            *self.results(),
            *self.feedback(),
        )


def _beside_steps(base: NavFactory, search: FormTrigger[Any], context: NavigationContext) -> Sequence[NavNode]:
    nodes = context.render(base)
    if nodes and isinstance(steps := nodes[0], Actions):
        return (replace(steps, items=(*steps.items, search)), *nodes[1:])
    return (*nodes, Actions((search,), key=f"{search.key}-row"))


__all__ = ["SearchPickHandler", "SearchPicker", "SearchPickerLayout", "SearchPickerView", "SearchProvider"]
