"""What someone measured on a build they made."""

from dataclasses import dataclass
from math import prod

from squid.core.builds.domain.timing import ENTRANCE_TIMINGS

type Dimensions = tuple[int | None, int | None, int | None]
"""Width, height, and depth in blocks; None leaves an individual dimension unknown."""

UNKNOWN_DIMENSIONS: Dimensions = (None, None, None)


@dataclass(frozen=True, slots=True, kw_only=True)
class BuildSize:
    """A build's outer dimensions and the volume its submitter gave."""

    dimensions: Dimensions = UNKNOWN_DIMENSIONS
    dimensions_approximate: bool = False
    reported_volume: int | None = None
    reported_volume_approximate: bool = False

    @property
    def calculated_volume(self) -> int | None:
        sides = [side for side in self.dimensions if side is not None]
        return prod(sides) if len(sides) == 3 else None

    @property
    def volume_conflict(self) -> bool:
        return (
            self.reported_volume is not None
            and self.calculated_volume not in (None, self.reported_volume)
            and not self.reported_volume_approximate
            and not self.dimensions_approximate
        )

    @property
    def volume(self) -> tuple[int | None, bool]:
        """The volume and whether it is approximate.

        Prefers exact measurements, then dimensions when both have the same precision.
        """
        calculated = self.calculated_volume
        if self.reported_volume is not None and (
            calculated is None or (self.dimensions_approximate and not self.reported_volume_approximate)
        ):
            return self.reported_volume, self.reported_volume_approximate
        return calculated, calculated is not None and self.dimensions_approximate

    @property
    def tile_volume(self) -> tuple[int | None, bool]:
        """`volume` for one tile. A given volume always wins, because tiles can overlap their neighbours."""
        if self.reported_volume is not None:
            return self.reported_volume, self.reported_volume_approximate
        return self.volume


@dataclass(frozen=True, slots=True, kw_only=True)
class EntranceSpec:
    """An entrance's opening and its timings in game ticks."""

    door_dimensions: Dimensions = UNKNOWN_DIMENSIONS
    normal_opening_time: int | None = None
    normal_closing_time: int | None = None
    visible_opening_time: int | None = None
    visible_closing_time: int | None = None
    opening_reset_time: int | None = None
    closing_reset_time: int | None = None
    normal_opening_time_approximate: bool = False
    normal_closing_time_approximate: bool = False
    visible_opening_time_approximate: bool = False
    visible_closing_time_approximate: bool = False
    opening_reset_time_approximate: bool = False
    closing_reset_time_approximate: bool = False

    def __post_init__(self) -> None:
        for name in ENTRANCE_TIMINGS:
            if getattr(self, name) is None:
                object.__setattr__(self, f"{name}_approximate", False)

    def disputed_by(self, opening_time: int | None, closing_time: int | None) -> bool:
        """Whether another measurement differs from a time given here as exact."""
        return any(
            stated is not None and measured is not None and not approximate and stated != measured
            for stated, approximate, measured in (
                (self.normal_opening_time, self.normal_opening_time_approximate, opening_time),
                (self.normal_closing_time, self.normal_closing_time_approximate, closing_time),
            )
        )

    @property
    def opening(self) -> tuple[int, int, int] | None:
        """The opening once its width and height are known. An unknown depth means one block."""
        width, height, depth = self.door_dimensions
        return (width, height, depth or 1) if width is not None and height is not None else None


@dataclass(frozen=True, slots=True, kw_only=True)
class DoorMeasurements(EntranceSpec):
    """One door that someone built and measured, or one tile of a tileable door."""

    size: BuildSize = BuildSize()
