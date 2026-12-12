"""Search-then-pick interaction for non-platform domain entities."""

from collections.abc import Awaitable, Callable, Sequence
from functools import partial
from typing import override

from squid_reactivity import state
from squid_ui import nav, pages
from squid_ui.authoring.semantic import Choice, DocumentLike, LayoutNode, Tone
from squid_ui.chrome import CHROME_CONTEXT, DEFAULT_CHROME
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
from squid_ui.interactions import ActionEvent, ChoiceEvent, SubmitEvent
from squid_ui.interactions.forms import FormSpec, TextField
from squid_ui.planning.pagination.navigation import NAV_FACTORY_CONTEXT
from squid_ui.runtime.definition import Component
from squid_ui.sources import BatchSource
from squid_ui_widgets._content import require_key
from squid_ui_widgets._source_page import DEFAULT_LOADING_COPY, LoadingCopy, SourceBindings
from squid_ui_widgets.browsing import BrowseSession, BrowseSnapshot

type SearchProvider[ItemT] = Callable[[str], BatchSource[ItemT]]
type SearchPickHandler[ItemT] = Callable[[ActionEvent, tuple[ItemT, ...]], Awaitable[None]]


class SearchPicker[ItemT](Component):
    """Search a batch source and retain picked items across query changes.

    With maximum=1 a new pick replaces the previous one. Higher limits allow
    selecting several visible results at once and accumulating picks across pages.
    Pick callbacks run after local state changes. The host owns durable persistence.
    Pass `initial_source` to show results before the first query. Clearing a query
    searches for the empty string. `hide_search_when_complete` skips the search
    control when the unfiltered results fit in a single batch.
    """

    query: str | None = state(None)
    picked: tuple[ItemT, ...] = state(())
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
        on_pick: SearchPickHandler[ItemT],
        pagination: pages.Pagination | None = None,
        initial_source: BatchSource[ItemT] | None = None,
        copy: LoadingCopy = DEFAULT_LOADING_COPY,
        show_heading: bool = True,
        search_label: TextLike | None = None,
        show_query: bool = False,
        hide_search_when_complete: bool = False,
    ) -> None:
        self.key = require_key(key, name="SearchPicker.key")
        if minimum < 0 or maximum < 1 or minimum > maximum:
            message = "SearchPicker bounds must satisfy 0 <= minimum <= maximum and maximum >= 1"
            raise ValueError(message)
        initial = tuple(picked)
        identities = tuple(identity(item) for item in initial)
        if len(initial) > maximum:
            message = "SearchPicker.picked exceeds maximum"
            raise ValueError(message)
        if not all(identities) or len(set(identities)) != len(identities):
            message = "SearchPicker.picked identities must be nonempty and unique"
            raise ValueError(message)
        self.search = search
        self.identity = identity
        self.label = label
        self.description = description
        self.minimum = minimum
        self.maximum = maximum
        self.picked = initial
        self.on_pick = on_pick
        self.pagination = pagination or pages.auto()
        self.copy = copy
        self.show_heading = show_heading
        self.search_label = search_label
        self.show_query = show_query
        self.hide_search_when_complete = hide_search_when_complete
        if initial_source is not None:
            self.session = BrowseSession(initial_source, identity=identity, pagination=self.pagination)

    async def _searched(self, event: SubmitEvent) -> None:
        query = str(event.values.get("query") or "").strip()
        source = self.search(query)
        self.query = query
        if self.session is None:
            self.session = BrowseSession(source, identity=self.identity, pagination=self.pagination)
        else:
            self.session.reset(source)

    async def _selected(self, revision: int, replacing: str | None, event: ChoiceEvent) -> None:
        """Add the selected visible results within configured bounds."""
        if replacing != self._replacing or not 1 <= len(event.selected) <= self.maximum:
            return
        if self.session is None or self.session.revision != revision:
            return
        current = self.session.snapshot
        if current is None:
            return
        visible = dict(zip(current.loaded.keys, current.loaded.batch.items, strict=True))
        if any(key not in visible for key in event.selected):
            return
        identities = tuple(map(self.identity, self.picked))
        additions = tuple(visible[key] for key in dict.fromkeys(event.selected) if key not in identities)
        if replacing is not None:
            if replacing not in identities or len(additions) != 1:
                return
            index = identities.index(replacing)
            updated = (*self.picked[:index], *additions, *self.picked[index + 1 :])
            self._replacing = None
        else:
            updated = additions if self.maximum == 1 else (*self.picked, *additions)
        if not additions or len(updated) > self.maximum:
            return
        self.picked = updated
        await self.on_pick(event, updated)

    async def _remove(self, identity: str, event: ActionEvent) -> None:
        """Remove one picked identity without crossing the minimum."""
        if len(self.picked) <= self.minimum:
            return
        updated = tuple(item for item in self.picked if self.identity(item) != identity)
        if updated == self.picked:
            return
        self.picked = updated
        await self.on_pick(event, updated)

    async def _edit(self, identity: str | None, _event: ActionEvent) -> None:
        self._replacing = identity

    def _picked_nodes(self) -> tuple[LayoutNode, ...]:
        """A fixed-size set must allow a swap without publishing a partial selection."""
        chrome = self.inject(CHROME_CONTEXT, DEFAULT_CHROME)
        nodes: list[LayoutNode] = []
        for item in self.picked:
            identity = self.identity(item)
            if self._replacing is not None:
                if self._replacing != identity:
                    continue
                control = action(chrome.cancel, partial(self._edit, None), key=f"{self.key}.cancel.{identity}")
            elif self.minimum == self.maximum:
                control = (
                    action(chrome.edit, partial(self._edit, identity), key=f"{self.key}.edit.{identity}")
                    if self.maximum > 1 and len(self.picked) == self.maximum
                    else None
                )
            else:
                control = action(
                    chrome.remove,
                    partial(self._remove, identity),
                    key=f"{self.key}.remove.{identity}",
                    tone=Tone.DANGER,
                    available=len(self.picked) > self.minimum,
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
    def render(self) -> DocumentLike:
        """Render query input, retained picks, and result status."""
        chrome = self.inject(CHROME_CONTEXT, DEFAULT_CHROME)
        picked = self._picked_nodes()
        if self.maximum > 1 and len(self.picked) == self.maximum and self._replacing is None:
            return picked
        label = self.search_label or chrome.search
        field = (
            TextField(key="query", label=label, default=self.query, required=False)
            if self.query
            else TextField(key="query", label=label)
        )
        search_form = FormSpec(label, (field,))
        search_control = form_trigger(
            label,
            search_form,
            key=f"{self.key}.search",
            on_submit=self._searched,
        )
        session = self.session
        current = session.snapshot if session is not None else None
        if self.hide_search_when_complete and not self.query and current is not None:
            batch = current.loaded.batch
            if not batch.has_previous and not batch.has_next:
                search_control = None
        header = heading(chrome.search) if self.show_heading and search_control is not None else None
        query = paragraph(self.query).truncate() if self.show_query and self.query else None
        if session is None:
            return stack(header, query, *picked, search_control)

        self.provide(nav.current, session)
        bindings = SourceBindings(session, self.key, chrome, self.inject(NAV_FACTORY_CONTEXT, nav.auto))
        body = self._loaded_nodes(current, bindings) if current is not None else ()
        return stack(header, query, *picked, search_control, *body, *bindings.feedback(self.copy))

    def _loaded_nodes(self, current: BrowseSnapshot[ItemT], bindings: SourceBindings[ItemT]) -> tuple[ChildLike, ...]:
        """Render one result batch with navigation."""
        chrome = bindings.chrome
        session = bindings.session
        batch = current.loaded.batch
        entries = tuple(
            choice(
                self.label(item),
                key=key,
                description=self.description(item) if self.description is not None else None,
            )
            for key, item in zip(current.loaded.keys, batch.items, strict=True)
        )
        picker = (
            choices(
                *entries,
                key=f"{self.key}.results",
                on_change=partial(self._selected, session.revision, self._replacing),
                minimum=1,
                maximum=min(len(entries), max(1, self.maximum - len(self.picked))),
            ).windowed(continuation=bindings.continuation(item_kind=Choice))
            if entries
            else note(chrome.no_results)
        )
        return picker, *bindings.footer()


__all__ = ["SearchPickHandler", "SearchPicker", "SearchProvider"]
