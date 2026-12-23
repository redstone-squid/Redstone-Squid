"""The voting extension's public recount interface."""

from dataclasses import dataclass
from typing import Protocol

from squid.bot.events.spec import extension as domain_events_extension
from squid.bot.extensions import ExtensionSpec


class VoteRecount(Protocol):
    def is_recounting(self, vote_session_id: int) -> bool: ...

    async def recount(self, vote_session_id: int) -> tuple[bool, tuple[int, ...]]:
        """Return whether any ballot changed, and the cards that could not be fully counted."""
        ...


@dataclass(frozen=True, slots=True)
class VotingExports:
    recount: VoteRecount


extension: ExtensionSpec[VotingExports] = ExtensionSpec(
    id="voting", module="squid.bot.voting.cog", requires=(domain_events_extension.id,)
)
