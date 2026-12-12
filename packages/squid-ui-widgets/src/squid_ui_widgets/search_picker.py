"""Search-then-pick interaction for non-platform domain entities."""

from collections.abc import Awaitable, Callable, Sequence
from functools import partial
from typing import override

from squid_reactivity import state
from squid_reactivity.operations import Failed, Pending
from squid_ui.authoring.semantic import ControlOverflow, DocumentLike, LayoutNode, Tone
from squid_ui.chrome import CHROME_CONTEXT, DEFAULT_CHROME
from squid_ui.content.text import TextLike
from squid_ui.factories import (
    ChildLike,
    action,
    choice,
    choices,
    form_trigger,
    heading,
    note,
    paginated,
    paragraph,
    stack,
)
from squid_ui.factories import (
    actions as build_actions,
)
from squid_ui.interactions import ActionEvent, ChoiceEvent, SubmitEvent
from squid_ui.interactions.forms import FormSpec, TextField
from squid_ui.planning.pagination.navigation import NavigationContext, default_nav
from squid_ui.runtime.definition import Component
from squid_ui.sources import BatchSource, batch_footer
from squid_ui_widgets._content import require_key
from squid_ui_widgets._source_page import LoadingCopy, source_navigation_state
from squid_ui_widgets.browsing import BrowseSession, BrowseSnapshot, Movement

type SearchProvider[ItemT] = Callable[[str], BatchSource[ItemT]]
type SearchPickHandler[ItemT] = Callable[[ActionEvent, tuple[ItemT, ...]], Awaitable[None]]


SEARCH_LOADING_COPY = LoadingCopy(failed="Could not load results.")
"""Default copy for a search: what failed to load was results, not entries."""


class SearchPicker[ItemT](Component):
    """Search a batch source and retain picked items across query changes.

    With maximum=1 a new pick replaces the previous one. Higher limits allow
    selecting several visible results at once and accumulating picks across pages.
    Pick callbacks run after local state changes. The host owns durable persistence.
    Enable `hide_search_when_complete` if the unfiltered source provides every option.
    """

    query: str | None = state(None)
    picked: tuple[ItemT, ...] = state(())
    session: BrowseSession[ItemT] | None = state(None, opaque=True)

    def __init__(
        self,
        search: SearchProvider[ItemT],
        *,
        key: str = "lookup",
        identity: Callable[[ItemT], str],
        label: Callable[[ItemT], TextLike],
        description: Callable[[ItemT], TextLike] | None = None,
        minimum: int = 0,
        maximum: int = 1,
        picked: Sequence[ItemT] = (),
        on_pick: SearchPickHandler[ItemT],
        fetch_size: int = 10,
        copy: LoadingCopy = SEARCH_LOADING_COPY,
        show_heading: bool = True,
        search_label: TextLike | None = None,
        show_query: bool = False,
        hide_search_when_complete: bool = False,
    ) -> None:
        self.key = require_key(key, name="SearchPicker.key")
        if minimum < 0 or maximum < 1 or minimum > maximum:
            message = "SearchPicker bounds must satisfy 0 <= minimum <= maximum and maximum >= 1"
            raise ValueError(message)
        if fetch_size < 1:
            message = "SearchPicker.fetch_size must be positive"
            raise ValueError(message)
        initial = tuple(picked)
        identities = tuple(identity(item) for item in initial)
        if len(initial) > maximum:
            message = "SearchPicker.picked exceeds maximum"
            raise ValueError(message)
        if len(set(identities)) != len(identities):
            message = "SearchPicker.picked identities must be unique"
            raise ValueError(message)
        self.search = search
        self.identity = identity
        self.label = label
        self.description = description
        self.minimum = minimum
        self.maximum = maximum
        self.picked = initial
        self.on_pick = on_pick
        self.fetch_size = fetch_size
        self.copy = copy
        self.show_heading = show_heading
        self.search_label = search_label
        self.show_query = show_query
        self.hide_search_when_complete = hide_search_when_complete

    async def _searched(self, event: SubmitEvent) -> None:
        query = str(event.values["query"]).strip()
        source = self.search(query)
        self.query = query
        if self.session is None:
            self.session = BrowseSession(source, identity=self.identity, fetch_size=self.fetch_size)
        else:
            self.session.reset(source)

    async def _move(self, movement: Movement, revision: int, _event: ActionEvent) -> None:
        if self.session is not None:
            self.session.move(movement, revision=revision)

    async def _retry(self, revision: int, _event: ActionEvent) -> None:
        if self.session is not None:
            self.session.retry(revision=revision)

    async def _selected(self, revision: int, event: ChoiceEvent) -> None:
        """Add the selected visible results within configured bounds."""
        if not 1 <= len(event.selected) <= self.maximum:
            return
        if self.session is None or self.session.revision != revision:
            return
        current = self.session.snapshot
        if current is None:
            return
        visible = {self.identity(item): item for item in current.loaded.batch.items}
        if any(key not in visible for key in event.selected):
            return
        identities = {self.identity(item) for item in self.picked}
        additions = tuple(visible[key] for key in dict.fromkeys(event.selected) if key not in identities)
        updated = additions if self.maximum == 1 else (*self.picked, *additions)
        if not additions or len(updated) > self.maximum:
            return
        self.picked = updated
        await self.on_pick(event, updated)

    async def _remove(self, event: ActionEvent, identity: str) -> None:
        """Remove one picked identity without crossing the minimum."""
        if len(self.picked) <= self.minimum:
            return
        updated = tuple(item for item in self.picked if self.identity(item) != identity)
        if updated == self.picked:
            return
        self.picked = updated
        await self.on_pick(event, updated)

    def _picked_nodes(self) -> tuple[LayoutNode, ...]:
        """Render retained picks with identity-bound removal controls."""
        chrome = self.inject(CHROME_CONTEXT, DEFAULT_CHROME)
        nodes: list[LayoutNode] = []
        for item in self.picked:
            identity = self.identity(item)

            async def remove(event: ActionEvent, target: str = identity) -> None:
                await self._remove(event, target)

            nodes.append(
                stack(
                    paragraph(self.label(item)),
                    note(self.description(item)) if self.description is not None else None,
                    build_actions(
                        action(
                            chrome.remove,
                            remove,
                            key=f"{self.key}.remove.{identity}",
                            tone=Tone.DANGER,
                            available=len(self.picked) > self.minimum,
                        ),
                        key=f"{self.key}.remove-row.{identity}",
                        overflow=ControlOverflow.WRAP,
                    ),
                    key=f"{self.key}.picked.{identity}",
                ).unbreakable()
            )
        return (paginated(*nodes, key=f"{self.key}.picked"),) if len(nodes) > 1 else tuple(nodes)

    @override
    def render(self) -> DocumentLike:
        """Render query input, retained picks, and result status."""
        chrome = self.inject(CHROME_CONTEXT, DEFAULT_CHROME)
        picked = self._picked_nodes()
        if self.maximum > 1 and len(self.picked) == self.maximum:
            return picked
        label = self.search_label or chrome.search
        search_form = FormSpec(label, (TextField(key="query", label=label, default=self.query or ""),))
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
        query = paragraph(self.query) if self.show_query and self.query else None
        if session is None:
            return stack(header, query, *picked, search_control)

        operation = session.operation
        status = None if operation is None else operation.status
        failed = isinstance(status, Failed)
        message = self.copy.failed if failed else self.copy.loading if isinstance(status, Pending) else None
        if current is None:
            body = self._failure() if failed else (note(self.copy.loading),)
        else:
            body = self._loaded_nodes(current, status_text=message, retry=failed)
        return stack(header, query, *picked, search_control, *body)

    def _failure(self) -> tuple[LayoutNode, ...]:
        """Render a failed search with no stale results."""
        assert self.session is not None
        return (
            note(self.copy.failed),
            build_actions(
                action(self.copy.retry, partial(self._retry, self.session.revision), key=f"{self.key}.retry"),
                key=f"{self.key}.retry-row",
                overflow="menu",
            ),
        )

    def _loaded_nodes(
        self,
        current: BrowseSnapshot[ItemT],
        *,
        status_text: TextLike | None = None,
        retry: bool = False,
    ) -> tuple[ChildLike, ...]:
        """Render one result batch with navigation and status."""
        chrome = self.inject(CHROME_CONTEXT, DEFAULT_CHROME)
        assert self.session is not None
        batch = current.loaded.batch
        entries = tuple(
            choice(
                self.label(item),
                key=self.identity(item),
                description=self.description(item) if self.description is not None else None,
            )
            for item in batch.items
        )
        picker = (
            choices(
                *entries,
                key=f"{self.key}.results",
                on_change=partial(self._selected, self.session.revision),
                minimum=1,
                maximum=min(len(entries), max(1, self.maximum - len(self.picked))),
            ).windowed()
            if entries
            else note(chrome.no_results)
        )
        state = source_navigation_state(
            current.loaded, self.session.source.capabilities, key=self.key, fetch_size=self.fetch_size, chrome=chrome
        )
        navigation = (
            default_nav(
                NavigationContext(
                    state,
                    partial(self._move, "previous", self.session.revision),
                    partial(self._move, "next", self.session.revision),
                    chrome=chrome,
                )
            )
            if state is not None
            else ()
        )
        footer = batch_footer(chrome, self.session.source, current.loaded, self.fetch_size)
        return (
            picker,
            *navigation,
            note(status_text) if status_text is not None else None,
            build_actions(
                action(self.copy.retry, partial(self._retry, self.session.revision), key=f"{self.key}.retry"),
                key=f"{self.key}.retry-row",
                overflow="menu",
            )
            if retry
            else None,
            note(footer) if footer is not None else None,
        )


__all__ = ["SearchPickHandler", "SearchPicker", "SearchProvider"]
