"""Links to Discord messages, as given to commands that act on one."""

import re
from dataclasses import dataclass
from typing import Self

_PATTERN = re.compile(r"https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)")


@dataclass(frozen=True, slots=True)
class MessageLink:
    """The message a **Copy Message Link** URL points at."""

    guild_id: int
    channel_id: int
    message_id: int

    @classmethod
    def from_url(cls, url: str) -> Self | None:
        """Parse a link to a server message, or return None."""
        match = _PATTERN.fullmatch(url.strip())
        if match is None:
            return None
        return cls(*map(int, match.groups()))
