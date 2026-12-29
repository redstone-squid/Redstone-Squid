"""Private poll drafts awaiting publication."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel
from whenever import Instant

from squid.core.i18n import tr
from squid.core.voting.domain import PollScope, RoleWeight, VoteMenu, VoteVisibility
from squid.core.voting.errors import InvalidVoteConfigurationError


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


def local_start(value: str, timezone: str, now: Instant, delay: int | None = None) -> Instant:
    """Reject skipped and repeated wall times around daylight saving changes."""
    try:
        zone = ZoneInfo(timezone)
        if delay is not None:
            return now.add(seconds=delay)
        if value.lower().startswith("tomorrow "):
            day = now.to_stdlib().astimezone(zone).date() + timedelta(days=1)
            value = f"{day} {value[9:]}"
        local = datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=zone)
        if local.utcoffset() == local.replace(fold=1).utcoffset():
            return Instant(local)
    except ValueError, ZoneInfoNotFoundError, OverflowError:
        pass
    raise InvalidVoteConfigurationError(
        tr(t"poll-invalid-start = Enter a unique local time like 2027-01-05 18:00 and a time zone like Europe/Berlin.")
    )
