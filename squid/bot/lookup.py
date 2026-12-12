"""Search named domain objects in a child screen, keeping identifiers inside the selection."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any, override

import squid_ui as sl
import squid_ui.ext.discord as sd
import squid_ui_widgets as sp
from squid.bot.actors import user_install_only
from squid.bot.ui import tr
from squid.bot.utils.permissions import allows
from squid.core.suggestions.application import Candidate, rank
from squid.core.suggestions.application.ports import SuggestionAuthorizer
from squid.core.suggestions.domain import SourceKind, Suggestion, SuggestionRequest
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


type PickHandler = Callable[[sd.ActionEvent, Suggestion], Awaitable[None]]


class RequestAuthorizer:
    def __init__(self, request: sd.Request[Any, RedstoneSquid]) -> None:
        self.request = request

    async def allows(self, node: str) -> bool:
        return await allows(self.request, node)


class SuggestionSource:
    """Page a complete enumerable catalogue, or one explicitly bounded search result."""

    capabilities = sl.sources.SourceCapabilities(backward=True, offsets=True, count=sl.sources.CountPrecision.EXACT)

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
        self._items: tuple[Suggestion, ...] | None = None

    async def fetch(self, position: sl.sources.Position, fetch_size: int) -> sl.sources.Batch[Suggestion]:
        if self._items is None:
            request = replace(self.request, limit=0, query="") if self.enumerable else self.request
            result = await self.client.application_for(request.viewer).suggestions.suggest(
                request, authorizer=self.authorizer, raise_on_failure=True
            )
            self._items = (
                rank(self.request.query, (Candidate(item) for item in result.items), limit=len(result.items))
                if self.enumerable
                else result.items
            )
        return await sl.sources.list_source(self._items).fetch(position, fetch_size)


class LookupScreen(sd.Screen[Suggestion]):
    policy = sd.ResponseSpec(audience="personal", timeout=300, session=sd.SessionSpec("domain-lookup"))

    def __init__(
        self,
        title: sl.TextLike,
        client: RedstoneSquid,
        request: SuggestionRequest,
        authorizer: SuggestionAuthorizer,
        *,
        confirm: sl.TextLike | None,
    ) -> None:
        self.title = title
        self.confirm = confirm
        registry = client.current_application().suggestions.registry
        self.bounded = registry.resolve(request.source).kind is not SourceKind.ENUMERABLE

        def search(query: str) -> SuggestionSource:
            return SuggestionSource(client, replace(request, query=query), authorizer)

        self.picker = sp.SearchPicker(
            search,
            key="lookup",
            identity=lambda item: item.value,
            label=lambda item: item.label,
            description=lambda item: item.description or f"{item.kind} · {item.value[:8]}",
            on_pick=self._picked,
            fetch_size=25,
            hide_search_when_complete=not self.bounded,
        )

    @override
    async def on_load(self) -> None:
        self.picker.session = sp.BrowseSession(self.picker.search(""), identity=lambda item: item.value, fetch_size=25)

    async def _picked(self, event: sl.ActionEvent[Any], items: tuple[Suggestion, ...]) -> None:
        if self.confirm is None and items:
            self.complete(event, items[0])

    async def _confirm(self, event: sd.PressEvent) -> None:
        if self.picker.picked:
            self.complete(event, self.picker.picked[0])

    async def _cancel(self, event: sd.PressEvent) -> None:
        self.cancel(event)

    @override
    def render(self) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request], ...]:
        help_text = (
            (sl.note(tr(t"lookup-bounded = Up to 25 matches are shown. Search by name to narrow the results.")),)
            if self.bounded
            else ()
        )
        return (
            sl.heading(self.title),
            *help_text,
            self.picker,
            sl.actions(
                self.confirm is not None
                and sl.action(self.confirm, self._confirm, key="confirm", available=bool(self.picker.picked)),
                sl.action(tr(t"lookup-cancel = Cancel"), self._cancel, key="cancel"),
                key="lookup-actions",
                overflow="menu",
            ),
        )


async def pick(
    event: sd.ActionEvent[RedstoneSquid],
    source: str,
    title: sl.TextLike,
    on_pick: PickHandler,
    *,
    confirm: sl.TextLike | None = None,
    context: Mapping[str, str] | None = None,
) -> None:
    """Return a choice to its parent. Supply a confirmation label when the choice commits a change."""
    request = event.context
    assert request.root is not None
    parent = request.root.component
    assert isinstance(parent, sd.Screen)
    viewer = await request.client.actors.resolve(request)
    source_context = dict(context or {})
    if request.guild is not None and not user_install_only(request.interaction):
        source_context["guild_id"] = str(request.guild.id)
    child = LookupScreen(
        title,
        request.client,
        SuggestionRequest(source, context=source_context, viewer=viewer, locale=str(event.locale)),
        RequestAuthorizer(request),
        confirm=confirm,
    )

    async def selected(result: sd.ScreenResultEvent[Suggestion]) -> None:
        await on_pick(result, result.value)

    await parent.open_child(event, child, on_result=selected)
