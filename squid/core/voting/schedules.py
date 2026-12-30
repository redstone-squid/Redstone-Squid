"""Private poll drafts awaiting publication."""

from dataclasses import dataclass

from pydantic import BaseModel
from whenever import Instant

from squid.core.voting.domain import PollScope, RoleWeight, VoteMenu, VoteVisibility


class PollSettings(BaseModel):
    question: str
    description: str
    visibility: VoteVisibility
    duration_seconds: int
    menu: VoteMenu
    scope: PollScope
    role_weights: tuple[RoleWeight, ...]
    multiple_choice: bool
    winner_count: int


@dataclass(frozen=True, slots=True)
class ScheduledPoll:
    id: int
    account_id: int
    discord_id: int
    guild_id: int
    channel_id: int
    starts: Instant
    settings: PollSettings
    failures: int = 0
    failed: bool = False
