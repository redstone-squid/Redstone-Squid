"""Search named domain objects in a child screen, keeping identifiers inside the selection."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from typing import Any, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.app import RedstoneSquid
from squid.bot.routes import AppNode, AppRequest
from squid.bot.ui import tr
from squid.bot.utils.permissions import allows
from squid.core.suggestions.application import Candidate, rank
from squid.core.suggestions.application.ports import SuggestionAuthorizer
from squid.core.suggestions.domain import SourceKind, Suggestion, SuggestionRequest
from squid_ui.ext.discord import ActionEvent, PressEvent, Request, ResponseSpec, Screen, ScreenResultEvent, SessionSpec
from squid_ui.target_types import RenderTarget

type PickHandler = Callable[[ActionEvent, Suggestion], Awaitable[None]]


class RequestAuthorizer:
    def __init__(self, request: Request[Any, RedstoneSquid]) -> None:
        self.request = request

    async def allows(self, node: str) -> bool:
        return await allows(self.request, node)


class SuggestionSource:
    """Page a complete enumerable catalogue, or one explicitly bounded search result."""

    capabilities = ui.sources.SourceCapabilities(
        backward=True, offsets=True, fixed_groups=True, jumpable=True, count=ui.sources.CountPrecision.EXACT
    )

    def __init__(
        self,
        client: RedstoneSquid,
        request: SuggestionRequest,
        authorizer: SuggestionAuthorizer,
    ) -> None:
        self.client = client
        self.request = request
        self.authorizer = authorizer
        registry = client.current_application().suggestions.registry
        self.enumerable = registry.resolve(request.source).kind is SourceKind.ENUMERABLE
        self._results: ui.sources.ListSource[Suggestion] | None = None

    async def fetch(self, position: ui.sources.Position, fetch_size: int) -> ui.sources.Batch[Suggestion]:
        if self._results is None:
            request = replace(self.request, limit=0, query="") if self.enumerable else self.request
            result = await self.client.application_for(request.viewer).suggestions.suggest(
                request, authorizer=self.authorizer, raise_on_failure=True
            )
            self._results = ui.sources.ListSource(
                rank(self.request.query, (Candidate(item) for item in result.items), limit=len(result.items))
                if self.enumerable
                else result.items,
                fixed_groups=True,
            )
        return self._results.window(position, fetch_size)


async def suggestion_picker(
    event: ActionEvent[RedstoneSquid],
    source: str,
    on_pick: widgets.SearchPickHandler[Suggestion, AppRequest],
    *,
    key: str,
    label: Callable[[Suggestion], ui.TextLike] = lambda item: item.label,
    search_label: ui.TextLike | None = None,
    placeholder: ui.TextLike | None = None,
    context: Mapping[str, str] | None = None,
    maximum: int = 1,
    retain: bool = True,
    page_size: int = 25,
    listed: bool = False,
) -> widgets.SearchPicker[Suggestion, AppRequest]:
    """Search one suggestion source as the event's viewer, starting from the unfiltered results.

    An enumerable source hides its search while every option fits on one page. With
    `listed`, the page's options are also listed above the menu, because Discord shows
    only about five options of an open menu at a time.
    """
    request = event.context
    viewer = await request.client.actors.resolve(request)
    source_context = dict(context or {})
    if viewer.guild_id is not None:
        source_context["guild_id"] = str(viewer.guild_id)

    def search(query: str) -> SuggestionSource:
        suggestion = SuggestionRequest(
            source, query=query, context=source_context, viewer=viewer, locale=str(event.locale)
        )
        return SuggestionSource(request.client, suggestion, RequestAuthorizer(request))

    initial = search("")

    def layout(view: widgets.SearchPickerView[Suggestion, AppRequest]) -> ui.LayoutNode[RenderTarget, AppRequest]:
        return ui.stack(
            None
            if initial.enumerable
            else ui.note(tr(t"lookup-bounded = Up to 25 matches are shown. Search by name to narrow the results.")),
            ui.paragraph(view.query).truncate() if view.query else None,
            *view.picks(),
            None if initial.enumerable and view.complete else view.search_form,
            ui.bullets(*map(label, view.selection.visible.values()), key=f"{key}.listed")
            if listed and view.selection.visible and not view.full
            else None,
            *view.results(),
            *view.feedback(),
        )

    return widgets.SearchPicker(
        search,
        key=key,
        identity=lambda item: item.value,
        label=label,
        description=lambda item: item.description,
        on_pick=on_pick,
        maximum=maximum,
        retain=retain,
        pagination=ui.pages.auto(size=page_size),
        initial_source=initial,
        layout=layout,
        search_label=search_label,
        placeholder=placeholder,
    )


class LookupScreen(Screen[Suggestion, Any, RedstoneSquid]):
    policy = ResponseSpec(audience="personal", timeout=300, session=SessionSpec("domain-lookup"))

    def __init__(
        self, title: ui.TextLike, picker: widgets.SearchPicker[Suggestion, AppRequest], *, confirm: ui.TextLike | None
    ) -> None:
        self.title = title
        self.picker = picker
        self.confirm = confirm

    @override
    async def on_load(self) -> None:
        session = self.picker.session
        if session is not None and session.operation is not None:
            await session.operation.resolve()

    async def _confirm(self, event: PressEvent[RedstoneSquid]) -> None:
        if self.picker.picked:
            self.complete(event, self.picker.picked[0])

    async def _cancel(self, event: PressEvent[RedstoneSquid]) -> None:
        self.cancel(event)

    @override
    def render(self) -> tuple[AppNode, ...]:
        return (
            ui.heading(self.title),
            self.picker,
            ui.actions(
                self.confirm is not None
                and ui.action(self.confirm, self._confirm, key="confirm", available=bool(self.picker.picked)),
                ui.action(tr(t"lookup-cancel = Cancel"), self._cancel, key="cancel"),
                key="lookup-actions",
                overflow="menu",
            ),
        )


async def pick(
    event: ActionEvent[RedstoneSquid],
    source: str,
    title: ui.TextLike,
    on_pick: PickHandler,
    *,
    confirm: ui.TextLike | None = None,
    context: Mapping[str, str] | None = None,
) -> None:
    """Return a choice to its parent. Supply a confirmation label when the choice commits a change."""
    parent = event.context.root.component if event.context.root is not None else None
    assert isinstance(parent, Screen)

    async def picked(event: ui.ActionEvent[AppRequest], items: tuple[Suggestion, ...]) -> None:
        if confirm is None and items:
            child.complete(event, items[0])

    child = LookupScreen(
        title, await suggestion_picker(event, source, picked, key="lookup", context=context), confirm=confirm
    )

    async def selected(result: ScreenResultEvent[Suggestion]) -> None:
        await on_pick(result, result.value)

    await parent.open_child(event, child, on_result=selected)
