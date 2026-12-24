"""Community automation policies and decisions."""

from dataclasses import dataclass
from enum import Enum, auto


@dataclass(frozen=True, slots=True)
class RedstonerPolicy:
    """Configuration for granting the redstoner role from starboard posts."""

    starboard_author_id: int
    starboard_channel_id: int


class RedstonerDecisionKind(Enum):
    """Possible outcomes when evaluating a starboard post."""

    IGNORE = auto()
    MALFORMED = auto()
    GRANT = auto()


@dataclass(frozen=True, slots=True)
class RedstonerDecision:
    """Result of evaluating a starboard post."""

    kind: RedstonerDecisionKind
    member_id: int | None = None
    source_message_url: str | None = None
    reason: str | None = None
