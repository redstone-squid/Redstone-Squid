"""Domain values for unified build tags."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class TagAuthority(StrEnum):
    """Who controls a tag definition."""

    OFFICIAL = "official"
    USER = "user"


class TagSemanticKind(StrEnum):
    """The behavior associated with a tag definition."""

    RESTRICTION = "restriction"
    PATTERN = "pattern"
    SHOWCASE = "showcase"


@dataclass(frozen=True, slots=True)
class TagLink:
    key: str
    name: str
    kind: TagSemanticKind
    slug: str


class PatternGroup(StrEnum):
    """Pattern sections in listing order: modifiers first, as in titles, then the door rules' order."""

    MODIFIER = "modifier"
    DOOR_BLOCK_ARRANGEMENT = "door_block_arrangement"
    DOOR_BLOCK_COMPOSITION = "door_block_composition"
    HALLWAY_ARRANGEMENT = "hallway_arrangement"
    HALLWAY_COMPOSITION = "hallway_composition"


class TagValueType(StrEnum):
    """The scalar value attached to a tag."""

    NONE = "none"
    NUMERIC = "numeric"
    TEXT = "text"
    BOOLEAN = "boolean"


class RecordOperator(StrEnum):
    """How a tag assignment satisfies a record-category predicate."""

    PRESENT = "present"
    EXACT = "exact"
    AT_MOST = "at_most"
    AT_LEAST = "at_least"


class TagModerationStatus(StrEnum):
    """Publication state of a tag definition."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    ARCHIVED = "archived"


type TagValue = Decimal | str | bool | None
