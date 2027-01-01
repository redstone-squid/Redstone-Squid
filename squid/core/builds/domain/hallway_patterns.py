"""Hallway cross sections and lining materials in door-local coordinates."""

from collections.abc import Iterator
from dataclasses import dataclass

from squid.core.builds.domain.door_patterns import Opening, Point


def hallway_outlines(width: int, height: int) -> Iterator[tuple[str, frozenset[Point]]]:
    """Generate the canonical outlines with the origin at bottom left."""
    if width == height == 5:
        yield "banana", frozenset((x, y) for x in range(5) for y in range(max(0, x - 2), x + 1))
    if height < 2:
        return
    if width == height:
        yield "right_triangle", frozenset((x, y) for y in range(height) for x in range(width - y))
        if width >= 3:
            yield (
                "diamond",
                frozenset(
                    (x, y)
                    for y in range(height)
                    for x in range(width)
                    if min(x, width - 1 - x) + min(y, height - 1 - y) >= (width - 1) // 2
                ),
            )
    if width == 2 * height - 1:
        yield "triangle", frozenset((x, y) for y in range(height) for x in range(y, width - y))


@dataclass(frozen=True, slots=True)
class HallwaySlice:
    opening: Opening
    open_lining: frozenset[str]
    closed_lining: frozenset[str]
    open_ring: frozenset[str]
    tracks: frozenset[int]

    @property
    def tnt(self) -> bool:
        return self.open_lining == self.closed_lining == frozenset({"tnt"})

    @property
    def stargate(self) -> bool:
        return self.open_lining == frozenset({"glass"}) and self.closed_lining == self.open_ring == frozenset(
            {"quartz_like"}
        )

    @property
    def rail(self) -> str | None:
        width = self.opening.width
        mid = width // 2
        if self.tracks in (frozenset({mid}), frozenset({(width - 1) // 2})):
            return "rail"
        if self.tracks == frozenset({mid - 1, mid + width % 2}):
            return "dual_rail"
        return None

    @staticmethod
    def surround(outline: frozenset[Point]) -> frozenset[Point]:
        return frozenset(
            neighbor
            for x, y in outline
            for neighbor in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))
            if neighbor not in outline
        )


@dataclass(frozen=True, slots=True)
class HallwayPatterns:
    shapes: tuple[str, ...]
    rail: str | None
    hidden: bool
    full_stargate: bool
    full_tnt: bool

    @classmethod
    def measure(cls, slices: list[HallwaySlice]) -> HallwayPatterns:
        first = slices[0]
        opening = first.opening
        shapes = tuple(
            key
            for key, outline in hallway_outlines(opening.width, opening.height)
            if all(section.opening.outline == outline for section in slices)
        )
        return cls(
            shapes,
            first.rail if all(section.rail == first.rail for section in slices) else None,
            all(section.open_lining == section.closed_lining == frozenset({"quartz_like"}) for section in slices),
            all(section.stargate for section in slices),
            # A hallway one block deep is only the frame.
            len(slices) > 1 and all(section.tnt for section in slices),
        )

    def for_door(self, section: HallwaySlice, materials: tuple[str, ...], *, flat: bool) -> tuple[str, ...]:
        result = list(self.shapes)
        if self.rail:
            result.append(self.rail)
        if self.hidden and "sand" in materials:
            result.append("hidden_sand")
        if "tnt" in materials and section.tnt:
            result.append("full_tnt" if self.full_tnt else "semi_tnt")
        if flat and "glass" in materials and section.stargate:
            result.append("full_stargate" if self.full_stargate else "stargate")
        return tuple(result)
