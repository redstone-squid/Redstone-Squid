"""Whether a door is one size, expands by formula, or repeats a tile.

Only a fixed door's measurements describe the door itself. The other forms keep the measurements
of the door in the photo as an example, so a reader has to say what it wants from each form.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.measurements import DoorMeasurements
from squid.core.tags.domain.official import Trait
from squid.core.tags.official import OFFICIAL_TAGS


class DoorFormKind(StrEnum):
    FIXED = "fixed"
    EXPANDABLE = "expandable"
    TILEABLE = "tileable"

    @classmethod
    def from_tag(cls, key: str | None) -> DoorFormKind | None:
        """The kind a restriction names, such as expandable for *infinite expandable*; None for other tags."""
        if OFFICIAL_TAGS.has(key, Trait.TILEABLE):
            return cls.TILEABLE
        return cls.EXPANDABLE if key in OFFICIAL_TAGS.expansion_keys else None

    @classmethod
    def of(cls, keys: Iterable[str | None], *, has_formulas: bool, has_tile: bool) -> DoorFormKind:
        """The kind a door's restrictions name, or else the one its facts imply."""
        named = {cls.from_tag(key) for key in keys}
        for kind in (cls.TILEABLE, cls.EXPANDABLE):
            if kind in named:
                return kind
        if has_tile:
            return cls.TILEABLE
        return cls.EXPANDABLE if has_formulas else cls.FIXED

    def with_tag(self, keys: Sequence[str]) -> tuple[str, ...]:
        """`keys` without the restrictions of other kinds, and with one that names this kind."""
        kept = tuple(key for key in keys if self.from_tag(key) in (None, self))
        if self is DoorFormKind.FIXED or any(self.from_tag(key) is self for key in kept):
            return kept
        return (*kept, self.value)


@dataclass(frozen=True, slots=True)
class FixedDoor:
    measured: DoorMeasurements

    @property
    def pictured(self) -> DoorMeasurements:
        return self.measured


@dataclass(frozen=True, slots=True)
class ExpandableDoor:
    """A door that can be built at many sizes."""

    formulas: ExpansionFormulas | None = None
    """None when nobody has said how it expands. A document can also hold only a description."""
    example: DoorMeasurements = DoorMeasurements()
    kind: Literal["expandable"] = "expandable"
    schema_version: Literal[1] = 1

    @property
    def pictured(self) -> DoorMeasurements:
        return self.example


@dataclass(frozen=True, slots=True)
class TileableDoor:
    """A door made of copies of one tile side by side."""

    tile: DoorMeasurements | None = None
    """One tile's opening, size and timings, or None until someone adds them."""
    example: DoorMeasurements = DoorMeasurements()
    kind: Literal["tileable"] = "tileable"
    schema_version: Literal[1] = 1

    @property
    def pictured(self) -> DoorMeasurements:
        return self.example


type MultiSizeDoor = ExpandableDoor | TileableDoor
"""A door that comes in more than one size."""
type DoorForm = FixedDoor | MultiSizeDoor
