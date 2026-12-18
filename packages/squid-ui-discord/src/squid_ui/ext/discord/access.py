"""Decide who may drive a mounted Discord component.

MessageRoot checks its AccessPolicy before dispatching an interaction; the response
audience separately controls who can see it. A policy says whose conversation a
message is, not what anyone may do, so services still check permissions on every
action. An application whose owners depend on its permissions implements
AccessPolicy by asking its permission engine, which refuses before any handler runs.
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
    """The actor may not use this message and is not offered anything else.

    Without a reason they see the root's usual "belongs to someone else" refusal.
    """

    reason: TextLike | None = None


@dataclass(frozen=True, slots=True)
class Outsider:
    """The actor may not use this message, but the screen may send them one of their own.

    Without such an answer they are refused like Denied.
    """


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
