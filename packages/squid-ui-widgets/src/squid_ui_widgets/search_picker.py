"""Search-then-pick interaction for non-platform domain entities."""

from collections.abc import Callable, Sequence
from functools import partial
from typing import override

import squid_ui as ui
from squid_reactivity import state
from squid_ui import nav, pages
from squid_ui.authoring.semantic import Choice, DocumentLike, LayoutNode, Tone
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
from squid_ui.runtime.definition import Component
from squid_ui.sources import BatchSource
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._content import require_key
from squid_ui_widgets._source_page import DEFAULT_LOADING_COPY, BrowseControls, LoadingCopy
from squid_ui_widgets.browsing import BrowseSession
from squid_ui_widgets.selection import Selection, SelectionControls, SelectionHandler

type SearchProvider[ItemT] = Callable[[str], BatchSource[ItemT]]
type SearchPickHandler[ItemT, ContextT = object] = SelectionHandler[ItemT, ContextT]


class SearchPicker[ItemT, ContextT = object](Component[RenderTarget, ContextT]):
    """Search a batch source and retain picked items across query changes.

    With maximum=1 a new pick replaces the previous one. Higher limits allow
    selecting several visible results at once and accumulating picks across pages.
    Pick callbacks run after local state changes. The host owns durable persistence.
    Pass `initial_source` to show results before the first query. Clearing a query
    searches for the empty string. `hide_search_when_complete` skips the search
    control when the unfiltered results fit in a single batch. With `retain=False`,
    each submission calls `on_pick` without adding rows for past results.
    """

    query: str | None = state(None)
    _replacing: str | None = state(None)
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
        show_heading: bool = True,
        search_label: TextLike | None = None,
        show_query: bool = False,
        hide_search_when_complete: bool = False,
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
        self.pagination = pagination or pages.auto()
        self.copy = copy
        self.show_heading = show_heading
        self.search_label = search_label
        self.show_query = show_query
        self.hide_search_when_complete = hide_search_when_complete
        if initial_source is not None:
            self.session = BrowseSession(initial_source, identity=identity, pagination=self.pagination)

    @property
    def picked(self) -> tuple[ItemT, ...]:
        return self.selection.picked

    async def _changed(self, event: ActionEvent[ContextT], items: tuple[ItemT, ...]) -> None:
        self._replacing = None
        await self.on_pick(event, items)

    async def _searched(self, event: SubmitEvent[ContextT]) -> None:
        query = str(event.values.get("query") or "").strip()
        source = self.search(query)
        self.query = query
        if self.session is None:
            self.session = BrowseSession(source, identity=self.identity, pagination=self.pagination)
        else:
            self.session.reset(source)

    async def _edit(
        self, controls: SelectionControls[ItemT, ContextT], identity: str | None, _event: ActionEvent[ContextT]
    ) -> None:
        if controls.current and (identity is None or identity in self.selection.keys):
            self._replacing = identity

    def _picked_nodes(
        self, controls: SelectionControls[ItemT, ContextT]
    ) -> tuple[LayoutNode[RenderTarget, ContextT], ...]:
        """A fixed-size set must allow a swap without publishing a partial selection."""
        chrome = ui.use(ui.chrome.current, default=ui.chrome.default)
        nodes: list[LayoutNode[RenderTarget, ContextT]] = []
        picked = self.picked
        for identity, item in zip(self.selection.keys, picked, strict=True):
            if self._replacing is not None:
                if self._replacing != identity:
                    continue
                control = action(
                    chrome.cancel, partial(self._edit, controls, None), key=f"{self.key}.cancel.{identity}"
                )
            elif self.selection.minimum == self.selection.maximum:
                control = (
                    action(chrome.edit, partial(self._edit, controls, identity), key=f"{self.key}.edit.{identity}")
                    if self.selection.maximum > 1 and len(picked) == self.selection.maximum
                    else None
                )
            else:
                control = action(
                    chrome.remove,
                    controls.remove(identity),
                    key=f"{self.key}.remove.{identity}",
                    tone=Tone.DANGER,
                    available=len(picked) > self.selection.minimum,
                )
            row = action_row(control, key=f"{self.key}.picked-row.{identity}")
            description = self.description(item) if self.description is not None else None
            nodes.append(
                stack(
                    paragraph(self.label(item)),
                    note(description) if description else None,
                    row.optional() if control is not None and not control.available else row,
                    key=f"{self.key}.picked.{identity}",
                ).unbreakable()
            )
        return (paginated(*nodes, key=f"{self.key}.picked"),) if len(nodes) > 1 else tuple(nodes)

    @override
    def render(self) -> DocumentLike[RenderTarget, ContextT]:
        """Render query input, retained picks, and result status."""
        chrome = ui.use(ui.chrome.current, default=ui.chrome.default)
        session = self.session
        bindings = session.controls(key=self.key) if session is not None else None
        loaded = bindings.loaded if bindings is not None else None

        def revision() -> tuple[bool, str | None]:
            # Turning a split page keeps the loaded batch. A new search or refresh replaces it.
            current = self.session.snapshot if self.session is not None else None
            return (current.loaded if current is not None else None) is loaded, self._replacing

        controls = self.selection.controls(loaded if loaded is not None else (), revision=revision)
        picked = self._picked_nodes(controls)
        if self.selection.maximum > 1 and len(self.picked) == self.selection.maximum and self._replacing is None:
            return picked
        label = self.search_label or chrome.search
        field = (
            TextField(key="query", label=label, default=self.query, required=False)
            if self.query
            else TextField(key="query", label=label)
        )
        search_form = FormSpec[ContextT](label, (field,))
        search_control = form_trigger(
            label,
            search_form,
            key=f"{self.key}.search",
            on_submit=self._searched,
        )
        if self.hide_search_when_complete and not self.query and loaded is not None:
            batch = loaded.batch
            if not batch.has_previous and not batch.has_next:
                search_control = None
        header = heading(chrome.search) if self.show_heading and search_control is not None else None
        query = paragraph(self.query).truncate() if self.show_query and self.query else None
        if bindings is None:
            return stack(header, query, *picked, search_control)

        ui.provide(nav.current, bindings.session)
        body = self._loaded_nodes(bindings, controls) if loaded is not None else ()
        return stack(header, query, *picked, search_control, *body, *bindings.feedback(self.copy))

    def _loaded_nodes(
        self,
        bindings: BrowseControls[ItemT],
        controls: SelectionControls[ItemT, ContextT],
    ) -> tuple[ChildLike[RenderTarget, ContextT], ...]:
        """Render one result batch with navigation."""
        chrome = bindings.chrome
        entries = tuple(
            choice(
                self.label(item),
                key=key,
                description=self.description(item) if self.description is not None else None,
            )
            for key, item in controls.visible.items()
        )
        picker = (
            choices(
                *entries,
                key=f"{self.key}.results",
                on_change=controls.add if self._replacing is None else controls.replace(self._replacing),
                minimum=1,
                maximum=min(len(entries), max(1, self.selection.maximum - len(self.picked))),
            ).windowed(continuation=bindings.continuation(item_kind=Choice))
            if entries
            else note(chrome.no_results)
        )
        return picker, *bindings.footer()


__all__ = ["SearchPickHandler", "SearchPicker", "SearchProvider"]
