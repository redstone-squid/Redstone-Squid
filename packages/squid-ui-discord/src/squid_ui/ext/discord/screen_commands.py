"""Let a slash command deliver its input to a screen the reader has open.

A select menu offers at most 25 options, while slash-command autocomplete can search a whole
catalogue. A screen that takes values from a command implements `command_input`. The command
finds those screens in the reader's channel, suggests from the one they used last, and
delivers the pick to it as one of the screen's own actions.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from secrets import token_urlsafe
from typing import Any, Protocol, runtime_checkable

import discord
from discord import app_commands
from squid_i18n import Text, resolve_text, source_text
from squid_ui.content.text import TextLike
from squid_ui.ext.discord import live
from squid_ui.ext.discord.access import Allowed
from squid_ui.ext.discord.command_tree import CommandTree
from squid_ui.ext.discord.messages.root import MessageRoot
from squid_ui.ext.discord.request import Request
from squid_ui.ext.discord.runtime import DiscordUIRuntime
from squid_ui.ext.discord.screen import Screen
from squid_ui.interactions import ActionEvent

type Suggest[T] = Callable[[discord.Interaction[Any], str], Awaitable[Sequence[tuple[str, T]]]]
type Accept[T] = Callable[[ActionEvent[Any], T], Awaitable[None]]

_PICK_PREFIX = "~"
_CHOICE_LIMIT = 25
_CHOICE_NAME_LIMIT = 100
_MAX_PICKS = 500


@dataclass(frozen=True, slots=True)
class CommandInput[T]:
    """What an open screen takes from a screen command."""

    target: TextLike
    """Names the screen in autocomplete, such as "Build #12"."""
    suggest: Suggest[T]
    """Labelled values matching typed text."""
    accept: Accept[T]
    """Runs on the screen with the chosen value. Reply with `event.notice`: the command waits for it."""


@runtime_checkable
class TakesCommandInput(Protocol):
    """A screen that takes values from screen commands."""

    def command_input(self, command: ScreenCommand) -> CommandInput[Any] | None:
        """What this screen takes from `command` now, or None."""
        ...


@dataclass(frozen=True, slots=True)
class CommandTarget:
    """An open screen that takes a command's input."""

    screen: Screen[Any, Any, Any]
    input: CommandInput[Any]
    label: str
    key: str

    async def deliver(self, request: Request[Any, Any], value: object) -> bool:
        """Run the screen's `accept` for the request's interaction; see `Screen.act`."""

        async def accept(event: ActionEvent[Any]) -> None:
            await self.input.accept(event, value)

        return await self.screen.act(request, accept)


class ScreenCommand:
    """A slash command whose input open screens can take.

    The command declares a value option and an optional target option named `target`. It wires
    `choices` and `target_choices` into their autocomplete, and its handler finds the screen
    with `target` or `picked`, then calls `CommandTarget.deliver`.

    A screen takes input by implementing `TakesCommandInput`. It is a target for readers it
    admits, in the channel where it was sent. Without an explicit target, the one used most
    recently receives the input.
    """

    def __init__(self, name: Text, *, target: Text) -> None:
        self.name = name
        self.target_option = target
        self._name = source_text(name, format="plain")
        self._target = source_text(target, format="plain")
        self._picks: dict[str, tuple[str, object]] = {}

    async def targets(self, interaction: discord.Interaction[Any]) -> list[CommandTarget]:
        """Screens in the interaction's channel that take this command's input, most recently used first."""
        runtime = DiscordUIRuntime.of(interaction)
        found: list[tuple[float, CommandTarget]] = []
        for root in live.message_roots():
            screen = root.component
            if (
                root.finished
                or not isinstance(screen, Screen)
                or not isinstance(screen, TakesCommandInput)
                or screen._screen_flow.scope is None
                or screen._screen_flow.scope.runtime is not runtime
                or _channel_id(root, screen) != interaction.channel_id
                or not isinstance(await root.access.check(interaction), Allowed)
            ):
                continue
            taken = screen.command_input(self)
            if taken is not None:
                label = resolve_text(taken.target, root.localization).plain()
                found.append((root.active_at, CommandTarget(screen, taken, label, root.id)))
        return [target for _, target in sorted(found, key=lambda item: item[0], reverse=True)]

    async def target(self, interaction: discord.Interaction[Any], key: str | None = None) -> CommandTarget | None:
        """The target named by `key`, or the most recently used one without a key."""
        targets = await self.targets(interaction)
        if key is None:
            return next(iter(targets), None)
        return next((target for target in targets if target.key == key), None)

    def picked(self, value: str) -> tuple[str, object] | None:
        """The target key and value of a choice the reader picked from `choices`."""
        return self._picks.get(value)

    @staticmethod
    def is_pick(value: str) -> bool:
        """Whether `value` came from `choices`, even if it has since been forgotten."""
        return value.startswith(_PICK_PREFIX)

    async def choices(self, interaction: discord.Interaction[Any], current: str) -> list[app_commands.Choice[str]]:
        """Suggestions from the targeted screen, each labelled with that screen.

        A choice's value is a short token for the suggestion, which `picked` resolves. Discord
        limits choice values to 100 characters, and a token can stand for any value type.
        """
        target = await self.target(interaction, getattr(interaction.namespace, self._target, None))
        if target is None:
            return []
        results: list[app_commands.Choice[str]] = []
        suffix = f" → {target.label}"
        for label, value in (await target.input.suggest(interaction, current))[:_CHOICE_LIMIT]:
            token = _PICK_PREFIX + token_urlsafe(9)
            self._picks[token] = (target.key, value)
            name = label[: max(_CHOICE_NAME_LIMIT - len(suffix), 1)] + suffix
            results.append(app_commands.Choice(name=name[:_CHOICE_NAME_LIMIT], value=token))
        while len(self._picks) > _MAX_PICKS:
            del self._picks[next(iter(self._picks))]
        return results

    async def target_choices(
        self, interaction: discord.Interaction[Any], current: str
    ) -> list[app_commands.Choice[str]]:
        folded = current.casefold()
        return [
            app_commands.Choice(name=target.label[:_CHOICE_NAME_LIMIT], value=target.key)
            for target in await self.targets(interaction)
            if folded in target.label.casefold()
        ][:_CHOICE_LIMIT]

    def mention(self, request: Request[Any, Any]) -> Text:
        """Text that puts this command in the reader's message box; see `CommandTree.mention`."""
        tree = getattr(request.client, "tree", None)
        if isinstance(tree, CommandTree):
            return tree.mention(self._name, guild=request.guild)
        return CommandTree.unknown(self._name)


def _channel_id(root: MessageRoot, screen: Screen[Any, Any, Any]) -> int | None:
    if root.address is not None:
        return root.address.channel_id
    # A reply to an interaction can be delivered before its address is known.
    interaction = None if screen.opening is None else screen.opening.interaction
    return None if interaction is None else interaction.channel_id
