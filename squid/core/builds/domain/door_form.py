"""Whether a door is one size, expands by formula, or repeats a tile.

Only a fixed door's measurements describe the door itself. The other forms keep the measurements
of the door in the photo as an example, so a reader has to say what it wants from each form.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Self

from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.domain.measurements import DoorMeasurements
from squid.core.tags.domain.official import Trait
from squid.core.tags.official import OFFICIAL_TAGS


class DoorKind(StrEnum):
    FIXED = "fixed"
    EXPANDABLE = "expandable"
    TILEABLE = "tileable"

    @classmethod
    def from_tags(cls, keys: Iterable[str | None], *, has_formulas: bool) -> Self:
        """The kind a door's restriction keys and formulas imply. Tileable tags win over formulas."""
        named = set(keys)
        if any(OFFICIAL_TAGS.has(key, Trait.TILEABLE) for key in named):
            return cls("tileable")
        return cls("expandable" if has_formulas or named & OFFICIAL_TAGS.expansion_keys else "fixed")


@dataclass(frozen=True, slots=True)
class FixedDoor:
    measured: DoorMeasurements

    @property
    def pictured(self) -> DoorMeasurements:
        return self.measured


@dataclass(frozen=True, slots=True)
class ExpandableDoor:
    """A door that can be built at many sizes."""

    formulas: DoorParameterization | None
    """None when nobody has said how it expands. A document can also hold only a description."""
    example: DoorMeasurements

    @property
    def pictured(self) -> DoorMeasurements:
        return self.example


@dataclass(frozen=True, slots=True)
class TileableDoor:
    """A door made of copies of one tile side by side."""

    tile: DoorMeasurements | None
    """One tile's opening, size and timings, or None until someone adds them."""
    example: DoorMeasurements

    @property
    def pictured(self) -> DoorMeasurements:
        return self.example


type DoorForm = FixedDoor | ExpandableDoor | TileableDoor
