"""Search named domain objects in a child screen, keeping identifiers inside the selection."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.ui import tr
from squid.bot.utils.permissions import allows
from squid.core.suggestions.application import Candidate, rank
from squid.core.suggestions.application.ports import SuggestionAuthorizer
from squid.core.suggestions.domain import SourceKind, Suggestion, SuggestionRequest
from squid_ui.ext.discord import ActionEvent, PressEvent, Request, ResponseSpec, Screen, ScreenResultEvent, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


type PickHandler = Callable[[ActionEvent, Suggestion], Awaitable[None]]


class RequestAuthorizer:
    def __init__(self, request: Request[Any, RedstoneSquid]) -> None:
        self.request = request

    async def allows(self, node: str) -> bool:
        return await allows(self.request, node)


class SuggestionSource:
    """Page a complete enumerable catalogue, or one explicitly bounded search result."""

    capabilities = ui.sources.SourceCapabilities(backward=True, offsets=True, count=ui.sources.CountPrecision.EXACT)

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
                else result.items
            )
        return self._results.window(position, fetch_size)


class LookupScreen(Screen[Suggestion]):
    policy = ResponseSpec(audience="personal", timeout=300, session=SessionSpec("domain-lookup"))

    def __init__(
        self,
        title: ui.TextLike,
        client: RedstoneSquid,
        request: SuggestionRequest,
        authorizer: SuggestionAuthorizer,
        *,
        confirm: ui.TextLike | None,
    ) -> None:
        self.title = title
        self.confirm = confirm

        def search(query: str) -> SuggestionSource:
            return SuggestionSource(client, replace(request, query=query), authorizer)

        initial = search("")
        self.bounded = not initial.enumerable
        self.picker = widgets.SearchPicker(
            search,
            key="lookup",
            identity=lambda item: item.value,
            label=lambda item: item.label,
            description=lambda item: item.description,
            on_pick=self._picked,
            pagination=ui.pages.auto(size=25),
            initial_source=initial,
            show_heading=False,
            show_query=True,
            hide_search_when_complete=not self.bounded,
        )

    @override
    async def on_load(self) -> None:
        session = self.picker.session
        if session is not None and session.operation is not None:
            await session.operation.resolve()

    async def _picked(self, event: ui.ActionEvent[Any], items: tuple[Suggestion, ...]) -> None:
        if self.confirm is None and items:
            self.complete(event, items[0])

    async def _confirm(self, event: PressEvent) -> None:
        if self.picker.picked:
            self.complete(event, self.picker.picked[0])

    async def _cancel(self, event: PressEvent) -> None:
        self.cancel(event)

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        help_text = (
            (ui.note(tr(t"lookup-bounded = Up to 25 matches are shown. Search by name to narrow the results.")),)
            if self.bounded
            else ()
        )
        return (
            ui.heading(self.title),
            *help_text,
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
    request = event.context
    assert request.root is not None
    parent = request.root.component
    assert isinstance(parent, Screen)
    viewer = await request.client.actors.resolve(request)
    source_context = dict(context or {})
    if viewer.guild_id is not None:
        source_context["guild_id"] = str(viewer.guild_id)
    child = LookupScreen(
        title,
        request.client,
        SuggestionRequest(source, context=source_context, viewer=viewer, locale=str(event.locale)),
        RequestAuthorizer(request),
        confirm=confirm,
    )

    async def selected(result: ScreenResultEvent[Suggestion]) -> None:
        await on_pick(result, result.value)

    await parent.open_child(event, child, on_result=selected)
