"""Hallway cross sections and lining materials in door-local coordinates."""

from collections.abc import Callable
from dataclasses import dataclass

from squid.core.builds.domain.door_patterns import Opening, Point


@dataclass(frozen=True, slots=True)
class HallwaySlice:
    """One sheet across the hallway, with the materials of the frame around it."""

    opening: Opening
    open_lining: frozenset[str]
    closed_lining: frozenset[str]
    open_ring: frozenset[str]
    tracks: frozenset[int]

    def lined_with(self, material: str) -> bool:
        return self.open_lining == self.closed_lining == frozenset({material})

    @staticmethod
    def surround(outline: frozenset[Point]) -> frozenset[Point]:
        return frozenset(
            neighbor
            for x, y in outline
            for neighbor in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))
            if neighbor not in outline
        )


@dataclass(frozen=True, slots=True)
class HallwayView:
    """The whole hallway, seen from the slice that holds the door."""

    door: HallwaySlice
    slices: tuple[HallwaySlice, ...]

    def throughout(self, test: Callable[[HallwaySlice], bool]) -> bool:
        return all(test(section) for section in self.slices)
