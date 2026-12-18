"""Decide who may interact with a mounted Discord component.

MessageRoot checks its AccessPolicy before dispatching an interaction. This controls
who may use the panel; the response audience separately controls who can see it.
An outsider is refused like a denied actor unless the root can answer them with a
message of their own, which is how a screen offers its own copy to someone else.
"""

from collections.abc import Awaitable, Callable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Protocol

import discord
from squid_ui.content.text import TextLike


@dataclass(frozen=True, slots=True)
class Allowed:
    """An access policy admitted the interaction."""


@dataclass(frozen=True, slots=True)
class Denied:
    """An access policy refused the interaction, optionally with host-supplied wording."""

    reason: TextLike | None = None


@dataclass(frozen=True, slots=True)
class Outsider:
    """The actor may not use this message, but may be sent something of their own instead."""


type AccessDecision = Allowed | Outsider | Denied


@dataclass(frozen=True, slots=True)
class OutsiderPress:
    """The control an outsider pressed, and the values they picked when it was a select menu."""

    key: str
    values: tuple[str, ...] = ()


type OutsiderAnswer = Callable[[discord.Interaction, OutsiderPress], Awaitable[bool]]
"""Send an outsider a message of their own, reporting False to refuse them instead."""


class AccessPolicy(Protocol):
    """Asynchronously decide whether an interaction may enter a mount's dispatch funnel."""

    async def check(self, interaction: discord.Interaction) -> AccessDecision: ...


@dataclass(frozen=True, slots=True)
class Everyone:
    """Allow every interaction."""

    async def check(self, interaction: discord.Interaction) -> AccessDecision:
        return Allowed()


@dataclass(frozen=True, slots=True)
class Owner:
    """Allow exactly one Discord user ID; everyone else is an outsider."""

    user_id: int

    async def check(self, interaction: discord.Interaction) -> AccessDecision:
        return Allowed() if interaction.user.id == self.user_id else Outsider()


@dataclass(frozen=True, slots=True, init=False)
class Users:
    """Allow a fixed set of Discord user IDs; everyone else is an outsider."""

    user_ids: frozenset[int]

    def __init__(self, user_ids: AbstractSet[int]) -> None:
        object.__setattr__(self, "user_ids", frozenset(user_ids))

    async def check(self, interaction: discord.Interaction) -> AccessDecision:
        return Allowed() if interaction.user.id in self.user_ids else Outsider()


@dataclass(frozen=True, slots=True)
class Check:
    """Delegate access to an application-provided asynchronous check."""

    callback: Callable[[discord.Interaction], Awaitable[AccessDecision]]

    async def check(self, interaction: discord.Interaction) -> AccessDecision:
        return await self.callback(interaction)
