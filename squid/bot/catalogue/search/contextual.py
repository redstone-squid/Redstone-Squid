"""Hand an editor's search over to /search and add what the reader picks."""

from collections.abc import Awaitable, Callable, Mapping
from typing import Any, override

import anyio
from discord import app_commands

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.routes import AppRequest
from squid.bot.ui import text_node, tr
from squid.bot.utils.autocomplete import (
    CHOICE_NAME_LIMIT,
    RESPONSE_BUDGET_SECONDS,
    BotInteraction,
    SuggestionChoice,
    suggest,
    suggests,
)
from squid.core.suggestions.domain import Suggestion
from squid_i18n import inline_code, source_text
from squid_ui.ext.discord import ChoiceEvent, PressEvent, Request, ResponseSpec, Screen, SessionKey, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target

_SEARCH_SECONDS = 120
_EXPIRED = tr(t"contextual-search-expired = This search ended. Use Search in the editor to start again.")
SEARCH = sd.ScreenCommand(tr(t"command-search-name = search"), target=tr(t"command-search-target-name = to"))
"""/search, which can also add what the reader picks to an editor that asked for it."""
SEARCH_SCOPE_NAME = tr(t"command-search-scope-name = scope")
_SCOPE_NAME = source_text(SEARCH_SCOPE_NAME, format="plain")
_query_autocomplete = suggests("search_query")


async def offer_search(
    request: AppRequest,
    screen: Screen[Any],
    *,
    source: str,
    target: ui.TextLike,
    context: Callable[[], Mapping[str, str]],
    accept: Callable[[ui.ActionEvent[Request], Suggestion], Awaitable[None]],
) -> None:
    """Let /search add a suggestion from `source` to `screen`, and tell the reader how."""

    async def suggest_matches(interaction: BotInteraction, query: str) -> list[tuple[str, Suggestion]]:
        registry = interaction.client.current_application().suggestions.registry
        result = await suggest(interaction, registry.resolve(source), query, context())
        return [(item.label, item) for item in result.items]

    SEARCH.offer(request, screen, target=target, suggest=suggest_matches, accept=accept, seconds=_SEARCH_SECONDS)
    command = SEARCH.mention(request)
    scope = inline_code(SEARCH_SCOPE_NAME)
    await request.respond(
        text_node(tr(t"contextual-search-prompt = Use {command} here within two minutes. Leave {scope} empty.")),
        audience="personal",
    )


async def search_autocomplete(
    interaction: BotInteraction, current: str
) -> list[SuggestionChoice] | list[app_commands.Choice[str]]:
    """Suggest from the editor that offered to take the search, or else from the catalogue."""
    if not getattr(interaction.namespace, _SCOPE_NAME, None):
        with anyio.move_on_after(RESPONSE_BUDGET_SECONDS):
            choices = await SEARCH.autocomplete(interaction, current)
            if choices is not None:
                return choices
    return await _query_autocomplete(interaction, current)


async def search_into_screen(request: AppRequest, query: str, *, target: str | None, scoped: bool) -> bool:
    """Add a /search result to the screen it targets. False means search the catalogue instead.

    An explicit target always goes to its screen. Otherwise a search without a scope goes to
    the newest screen that offered to take it.
    """
    interaction = request.interaction
    assert interaction is not None
    offer = SEARCH.resolve(interaction, target) if target is not None or not scoped else None
    if offer is None:
        if target is None and not SEARCH.is_pick(query):
            return False
        await request.respond(text_node(_EXPIRED), audience="personal")
        return True
    await request.defer("private")
    picked = offer.picked(query)
    if picked is not None:
        if not await offer.deliver(request, picked):
            await request.respond(text_node(_EXPIRED))
        return True
    if SEARCH.is_pick(query):
        await request.respond(text_node(_EXPIRED))
        return True
    matches = await offer.suggest(interaction, query)
    if not matches:
        command = SEARCH.mention(request)
        await request.respond(text_node(tr(t"contextual-search-empty = No matches. Try another query with {command}.")))
        return True

    async def accept(event: sd.ScreenResultEvent[Suggestion]) -> None:
        if not offer.live:
            await event.notice(_EXPIRED)
            return
        await offer.accept(event, event.value)

    picker = _SearchResults(offer.target, tuple(matches))
    picker.session_key = SessionKey.custom("contextual-search", (interaction.user.id, interaction.channel_id))
    await offer.screen.present_child(request, picker, on_result=accept)
    return True


class _SearchResults(Screen[Suggestion]):
    policy = ResponseSpec(audience="personal", timeout=_SEARCH_SECONDS, session=SessionSpec("contextual-search"))

    def __init__(self, title: str, matches: tuple[tuple[str, Suggestion], ...]) -> None:
        self.title = title
        self.matches = matches

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        return (
            ui.heading(self.title),
            ui.choices(
                *(
                    ui.choice(label[:CHOICE_NAME_LIMIT], key=str(index))
                    for index, (label, _) in enumerate(self.matches)
                ),
                on_change=self._pick,
                key="match",
                placeholder=tr(t"contextual-search-pick = Select a match to add it"),
            ),
            ui.actions(
                ui.action(tr(t"contextual-search-cancel = Cancel search"), self._cancel, key="cancel"),
                key="search-actions",
                overflow="menu",
            ),
        )

    async def _pick(self, event: ChoiceEvent) -> None:
        self.complete(event, self.matches[int(event.selected[0])][1])

    async def _cancel(self, event: PressEvent) -> None:
        self.cancel(event)
