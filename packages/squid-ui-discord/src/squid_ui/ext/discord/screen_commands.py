"""Let a slash command deliver its input to a screen the reader has open.

A select menu offers at most 25 options, while slash-command autocomplete can search a whole
catalogue. A screen that wants such a value offers to take it from a command, tells the reader
to run that command, and receives what they pick as one of its own actions.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from secrets import token_urlsafe
from time import monotonic
from typing import Any
from weakref import WeakKeyDictionary

import discord
from discord import app_commands
from squid_i18n import Text, inline_code, resolve_text, source_text
from squid_ui.content.text import TextLike
from squid_ui.ext.discord.command_tree import CommandTree
from squid_ui.ext.discord.request import Request
from squid_ui.ext.discord.runtime import DiscordUIRuntime
from squid_ui.ext.discord.screen import Screen
from squid_ui.interactions import ActionEvent

type Suggest[T] = Callable[[discord.Interaction[Any], str], Awaitable[Sequence[tuple[str, T]]]]
type Accept[T] = Callable[[ActionEvent[Request[Any]], T], Awaitable[None]]

_PICK_PREFIX = "~"
_CHOICE_NAME_LIMIT = 100
_MAX_PICKS = 100
_OFFERS_PER_READER = 5
_MAX_READERS = 256


@dataclass(eq=False)
class CommandOffer[T]:
    """A screen's offer to take one value from a slash command run in its channel."""

    screen: Screen[Any, Any, Any]
    target: str
    """Names the screen in autocomplete, such as "Build #12"."""
    suggest: Suggest[T]
    accept: Accept[T]
    expires_at: float
    token: str = field(default_factory=lambda: token_urlsafe(9))
    _picks: dict[str, T] = field(default_factory=dict)

    @property
    def live(self) -> bool:
        return monotonic() < self.expires_at and self.screen.close_reason is None

    async def choices(self, interaction: discord.Interaction[Any], current: str) -> list[app_commands.Choice[str]]:
        """Suggest values for `current`, each labelled with the target.

        A choice's value is a short token for the suggested value, which `picked` resolves.
        Discord limits choice values to 100 characters, and the token also lets a pick carry
        any value type.
        """
        results: list[app_commands.Choice[str]] = []
        suffix = f" → {self.target}"
        for label, value in await self.suggest(interaction, current):
            token = _PICK_PREFIX + token_urlsafe(9)
            self._picks[token] = value
            name = label[: max(_CHOICE_NAME_LIMIT - len(suffix), 1)] + suffix
            results.append(app_commands.Choice(name=name[:_CHOICE_NAME_LIMIT], value=token))
        while len(self._picks) > _MAX_PICKS:
            del self._picks[next(iter(self._picks))]
        return results

    def picked(self, value: str) -> T | None:
        """The suggestion the reader picked from autocomplete, if `value` is one."""
        return self._picks.get(value)

    async def deliver(self, request: Request[Any, Any], value: T) -> bool:
        """Run `accept` on the screen for the request's interaction; see `Screen.act`."""

        async def accept(event: ActionEvent[Request[Any]]) -> None:
            await self.accept(event, value)

        return self.live and await self.screen.act(request, accept)


class ScreenCommand:
    """A slash command whose input an open screen can take.

    Share one instance between the command and the screens. The command uses `name` and
    `target`, an optional option for choosing among open screens, then wires `autocomplete`
    and `target_autocomplete` into its options and checks `resolve` in its handler. A screen
    calls `offer`, usually from a button press, and tells the reader to run the command.

    Offers belong to one reader in one channel. Without an explicit target, the newest live
    offer receives the input.
    """

    def __init__(self, name: Text, *, target: Text) -> None:
        self.name = name
        self.target = target
        self._name = source_text(name, format="plain")
        self._target = source_text(target, format="plain")
        self._offers = WeakKeyDictionary[DiscordUIRuntime[Any], dict[tuple[int, int | None], list[CommandOffer[Any]]]]()

    def offer[T](
        self,
        request: Request[Any, Any],
        screen: Screen[Any, Any, Any],
        *,
        target: TextLike,
        suggest: Suggest[T],
        accept: Accept[T],
        seconds: float = 120,
    ) -> CommandOffer[T]:
        """Offer `screen` the command's input for `seconds` while it stays open.

        `suggest` maps typed text to labelled values for autocomplete; the command's handler
        can also call it for text the reader typed without picking. `accept` runs on the
        screen with the chosen value and should reply with `event.notice`, because the
        command's reply waits for it. A screen's new offer replaces its previous one.
        """
        interaction = request.interaction
        if interaction is None:
            msg = "offering a screen to a command requires an interaction"
            raise RuntimeError(msg)
        offers = self._offers.setdefault(request.runtime, {})
        key = (interaction.user.id, interaction.channel_id)
        live = [offer for offer in offers.pop(key, []) if offer.live and offer.screen is not screen]
        offer = CommandOffer(
            screen,
            resolve_text(target, request.localization).plain(),
            suggest,
            accept,
            monotonic() + seconds,
        )
        offers[key] = [*live[-(_OFFERS_PER_READER - 1) :], offer]
        while len(offers) > _MAX_READERS:
            del offers[next(iter(offers))]
        return offer

    def _live(self, interaction: discord.Interaction[Any]) -> list[CommandOffer[Any]]:
        """Live offers for the interaction's reader and channel, newest first."""
        offers = self._offers.get(DiscordUIRuntime.of(interaction), {})
        key = (interaction.user.id, interaction.channel_id)
        live = [offer for offer in offers.get(key, ()) if offer.live]
        if live:
            offers[key] = live
        else:
            offers.pop(key, None)
        return live[::-1]

    def resolve(self, interaction: discord.Interaction[Any], target: str | None = None) -> CommandOffer[Any] | None:
        """The offer named by a `target` choice, or the newest live offer without one."""
        live = self._live(interaction)
        if target is None:
            return next(iter(live), None)
        return next((offer for offer in live if offer.token == target), None)

    @staticmethod
    def is_pick(value: str) -> bool:
        """Whether `value` came from an offer's autocomplete, which may since have expired."""
        return value.startswith(_PICK_PREFIX)

    async def autocomplete(
        self, interaction: discord.Interaction[Any], current: str
    ) -> list[app_commands.Choice[str]] | None:
        """Suggestions from the targeted screen, or None when no screen takes the input."""
        offer = self.resolve(interaction, getattr(interaction.namespace, self._target, None))
        return None if offer is None else await offer.choices(interaction, current)

    async def target_autocomplete(
        self, interaction: discord.Interaction[Any], current: str
    ) -> list[app_commands.Choice[str]]:
        folded = current.casefold()
        return [
            app_commands.Choice(name=offer.target[:_CHOICE_NAME_LIMIT], value=offer.token)
            for offer in self._live(interaction)
            if folded in offer.target.casefold()
        ]

    def mention(self, request: Request[Any, Any]) -> Text:
        """Text that puts this command in the reader's message box; see `CommandTree.mention`."""
        tree = getattr(request.client, "tree", None)
        command = tree.get_command(self._name) if isinstance(tree, CommandTree) else None
        if isinstance(tree, CommandTree) and isinstance(command, app_commands.Command):
            return tree.mention(command, guild_id=None if request.guild is None else request.guild.id)
        return inline_code(f"/{self._name}")
