"""What each official door pattern looks like, for recognizing it in a schematic.

A door can have one pattern of each kind: how its blocks are arranged, what they are made of,
and what its hallway looks like. To teach the detector a pattern, add an entry to the matching
table and take its key out of UNDETECTED. An entry names what to look for. Finding the hallway
and comparing it with these tables happens in squid/core/schematics/domain/doors/patterns.py.
"""

from collections.abc import Callable, Iterable, Mapping, Set
from dataclasses import dataclass

from squid.core.builds.domain.door_patterns import (
    Cell,
    ContentRule,
    FrameTransform,
    Opening,
    Pattern,
    PatternRules,
    Phase,
    Point,
    Region,
)
from squid.core.builds.domain.hallway_patterns import HallwaySlice, HallwayView

type Fits = Callable[[Opening], bool]


def _panel(opening: Opening) -> Iterable[PatternRules]:
    yield PatternRules(frozenset((x, y, 0) for x, y in opening.outline))


def _funnel(opening: Opening) -> Iterable[PatternRules]:
    yield PatternRules(
        frozenset((x, y, min(x, y, opening.width - 1 - x, opening.height - 1 - y)) for x, y in opening.outline)
    )


def _vortex(opening: Opening) -> Iterable[PatternRules]:
    n = opening.width
    depths: dict[Point, int] = {}
    # Visit all four arms at the same depth before stepping inward.
    for depth in range(n // 2):
        for column in range(n - 2 - depth):
            x, y = column, n - 1 - depth
            for _ in range(4):
                depths.setdefault((x, y), depth)
                x, y = y, n - 1 - x

    # The remaining square (even) or cross (odd) closes the center.
    for point in opening.outline:
        depths.setdefault(point, (n - 1) // 2)

    blocks = set[Cell]()
    for (x, y), front in depths.items():
        neighbors = ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1))
        # A step of one already seals the passage. Back larger steps
        # up to the layer immediately before the deeper neighbor.
        stop = max(front + 1, *(depths.get(p, front) for p in neighbors))
        blocks.update((x, y, z) for z in range(front, stop))
    yield PatternRules(frozenset(blocks))


def _perforated(opening: Opening, filled: Callable[[int, int], bool]) -> PatternRules:
    face = frozenset((x, y, 0) for x, y in opening.outline)
    blocks = frozenset(cell for cell in face if filled(cell[0], cell[1]))
    return PatternRules(blocks, face - blocks)


def _onion(opening: Opening) -> Iterable[PatternRules]:
    yield _perforated(opening, lambda x, y: x in (0, opening.width - 1) or y in (0, opening.height - 1))


def _sissy_bar(opening: Opening) -> Iterable[PatternRules]:
    yield _perforated(opening, lambda x, y: min(y, opening.height - 1 - y) % 2 == 1)


def _checkerboard(opening: Opening) -> Iterable[PatternRules]:
    yield _perforated(opening, lambda x, y: (x + opening.height - 1 - y) % 2 == 0)


def _full_checkerboard(opening: Opening) -> Iterable[PatternRules]:
    for face in _checkerboard(opening):
        yield PatternRules(
            face.door_blocks | frozenset((x, y, 1) for x, y, _ in face.clear),
            face.clear,
            (ContentRule(Region.DOOR_BLOCKS, Phase.CLOSED, "quartz_like"),),
        )


def at_least(width: int, height: int) -> Fits:
    return lambda opening: opening.width >= width and opening.height >= height


def exactly(width: int, height: int) -> Fits:
    return lambda opening: (opening.width, opening.height) == (width, height)


def _even(opening: Opening) -> bool:
    return opening.width % 2 == opening.height % 2 == 0


@dataclass(frozen=True, slots=True)
class Arrangement:
    """Where the door blocks sit when the door is closed."""

    keys: tuple[str, ...]
    """Official patterns this shape stands for. A flat sheet has none of its own."""
    shape: Pattern
    fits: Fits = at_least(1, 1)
    facings: tuple[int, ...] = (1, -1)
    """Which ways the depth may grow along the hallway. A single sheet has only 0."""
    gaps_stay_open: bool = False
    """One layer of a solid door can look perforated, so require a clear view through the gaps."""
    any_outline: bool = False
    """Also applies to openings that are not rectangles."""

    @property
    def name(self) -> str:
        return "_".join(self.keys) or "flat"

    def applies_to(self, opening: Opening) -> bool:
        rectangular = len(opening.outline) == opening.width * opening.height
        return (rectangular or self.any_outline) and self.fits(opening)

    def facing(self, direction: int) -> Pattern:
        return self.shape.transformed(FrameTransform.INVERTED) if direction < 0 else self.shape


PANEL = Pattern(_panel)
FUNNEL = Pattern(_funnel)
CHECKERBOARD = Pattern(_checkerboard)
FULL_CHECKERBOARD = Pattern(_full_checkerboard)
PITCH = Pattern.surface(lambda x, y, w, h: y)
BAR = Pattern.surface(lambda x, y, w, h: min(y, h - 1 - y))

FLAT = Arrangement((), PANEL, facings=(0,), any_outline=True)
# Depth increases away from the viewer. x and y start at the bottom left.
ARRANGEMENTS = (
    FLAT,
    Arrangement(("onion",), Pattern(_onion), at_least(3, 3), facings=(0,), gaps_stay_open=True),
    Arrangement(("sissy_bar",), Pattern(_sissy_bar), at_least(1, 3), facings=(0,), gaps_stay_open=True),
    Arrangement(("checkerboard",), CHECKERBOARD, at_least(2, 2), facings=(0,), gaps_stay_open=True),
    # Turning an even checkerboard swaps its colors.
    Arrangement(
        ("checkerboard",),
        CHECKERBOARD.transformed(FrameTransform.VERTICAL),
        _even,
        facings=(0,),
        gaps_stay_open=True,
    ),
    Arrangement(("full_checkerboard",), FULL_CHECKERBOARD, at_least(2, 2)),
    Arrangement(("full_checkerboard",), FULL_CHECKERBOARD.transformed(FrameTransform.VERTICAL), _even),
    Arrangement(("funnel",), FUNNEL, at_least(3, 3)),
    # A Vault looks the same from both sides.
    Arrangement(("vault",), FUNNEL.dual(), at_least(3, 3), facings=(1,)),
    Arrangement(("cave",), Pattern.surface(lambda x, y, w, h: min(x, w - 1 - x) + min(y, h - 1 - y)), at_least(3, 3)),
    Arrangement(("asdjke",), Pattern.surface(lambda x, y, w, h: max(w - 1 - x, y) % 2), at_least(2, 2)),
    Arrangement(("corner",), Pattern.surface(lambda x, y, w, h: max(w, h) - 1 - max(w - 1 - x, y)), at_least(2, 2)),
    Arrangement(
        ("dual_cave_corner",), Pattern.surface(lambda x, y, w, h: min(x + y, w + h - 2 - x - y)), at_least(2, 2)
    ),
    Arrangement(("windows",), Pattern.surface(lambda x, y, w, h: 1 - x + y), exactly(2, 2)),
    Arrangement(
        ("gold_play_button",),
        Pattern.surface(lambda x, y, w, h: int(1 <= x <= 3 and abs(y - 2) <= 3 - x)),
        exactly(5, 5),
    ),
    Arrangement(("vortex",), Pattern(_vortex), lambda opening: opening.width == opening.height >= 4),
    Arrangement(("pitch",), PITCH, at_least(1, 2)),
    Arrangement(("yaw",), PITCH.transformed(FrameTransform.VERTICAL), at_least(2, 1)),
    Arrangement(("bar",), BAR, at_least(1, 3)),
    Arrangement(("vertical", "bar"), BAR.transformed(FrameTransform.VERTICAL), at_least(3, 1)),
)


def _center_column(opening: Opening) -> frozenset[Point]:
    if opening.width % 2 == 0:
        return frozenset()
    stripe = frozenset((opening.width // 2, y) for y in range(opening.height))
    return stripe if stripe < opening.outline else frozenset()


def _center(opening: Opening) -> frozenset[Point]:
    return opening.center


@dataclass(frozen=True, slots=True)
class Composition:
    """What the door blocks are made of."""

    key: str
    material: str
    columns: Callable[[Opening], frozenset[Point]] | None = None
    """Where the material goes, with quartz-like blocks everywhere else. None means every door block."""

    def describes(self, materials: Mapping[str, Set[Point]], opening: Opening) -> bool:
        """Check the columns each material fills across every layer of the door."""
        if self.columns is None:
            return materials.keys() == {self.material}
        columns = self.columns(opening)
        return (
            materials.keys() == {self.material, "quartz_like"}
            and materials[self.material] <= columns
            and columns.isdisjoint(materials["quartz_like"])
        )


COMPOSITIONS = (
    Composition("glass", "glass"),
    Composition("sand", "sand"),
    Composition("full_lamp", "redstone_lamp"),
    Composition("glass_stripe", "glass", _center_column),
    Composition("center_glass", "glass", _center),
    Composition("redstone_block_center", "redstone_block", _center),
    Composition("lamp", "redstone_lamp", _center),
)


def _outlined(outline: Callable[[int, int], Iterable[Point]], fits: Fits) -> Callable[[HallwayView], bool]:
    """Require one outline along the whole hallway, drawn from its width and height."""

    def test(hall: HallwayView) -> bool:
        opening = hall.slices[0].opening
        if not fits(opening):
            return False
        expected = frozenset(outline(opening.width, opening.height))
        return hall.throughout(lambda section: section.opening.outline == expected)

    return test


def _square(size: int) -> Fits:
    return lambda opening: opening.width == opening.height >= size


def _single_rail(section: HallwaySlice) -> bool:
    width = section.opening.width
    return section.tracks in (frozenset({width // 2}), frozenset({(width - 1) // 2}))


def _dual_rail(section: HallwaySlice) -> bool:
    width = section.opening.width
    return not _single_rail(section) and section.tracks == frozenset({width // 2 - 1, width // 2 + width % 2})


def _stargate(section: HallwaySlice) -> bool:
    quartz = frozenset({"quartz_like"})
    return section.open_lining == frozenset({"glass"}) and section.closed_lining == section.open_ring == quartz


def _full_tnt(hall: HallwayView) -> bool:
    # A hallway one block deep is only the frame.
    return len(hall.slices) > 1 and hall.throughout(lambda section: section.lined_with("tnt"))


@dataclass(frozen=True, slots=True)
class HallwayPattern:
    """What surrounds the door blocks."""

    key: str
    test: Callable[[HallwayView], bool]
    door: str | None = None
    """The material all door blocks must have. None accepts any door."""
    flat: bool = False
    """Applies only to a door one sheet deep."""

    def allows(self, materials: Mapping[str, Set[Point]], *, flat: bool) -> bool:
        return (self.door is None or materials.keys() == {self.door}) and (flat or not self.flat)


HALLWAY_PATTERNS = (
    HallwayPattern(
        "banana", _outlined(lambda w, h: ((x, y) for x in range(w) for y in range(max(0, x - 2), x + 1)), exactly(5, 5))
    ),
    HallwayPattern(
        "right_triangle", _outlined(lambda w, h: ((x, y) for y in range(h) for x in range(w - y)), _square(2))
    ),
    HallwayPattern(
        "diamond",
        _outlined(
            lambda w, h: (
                (x, y) for y in range(h) for x in range(w) if min(x, w - 1 - x) + min(y, h - 1 - y) >= (w - 1) // 2
            ),
            _square(3),
        ),
    ),
    HallwayPattern(
        "triangle",
        _outlined(
            lambda w, h: ((x, y) for y in range(h) for x in range(y, w - y)),
            lambda opening: opening.height >= 2 and opening.width == 2 * opening.height - 1,
        ),
    ),
    HallwayPattern("rail", lambda hall: hall.throughout(_single_rail)),
    HallwayPattern("dual_rail", lambda hall: hall.throughout(_dual_rail)),
    HallwayPattern(
        "hidden_sand", lambda hall: hall.throughout(lambda section: section.lined_with("quartz_like")), door="sand"
    ),
    HallwayPattern(
        "stargate",
        lambda hall: _stargate(hall.door) and not hall.throughout(_stargate),
        door="glass",
        flat=True,
    ),
    HallwayPattern("full_stargate", lambda hall: hall.throughout(_stargate), door="glass", flat=True),
    HallwayPattern("semi_tnt", lambda hall: hall.door.lined_with("tnt") and not _full_tnt(hall), door="tnt"),
    HallwayPattern("full_tnt", _full_tnt, door="tnt"),
)


def composition_keys(materials: Mapping[str, Set[Point]], opening: Opening) -> set[str]:
    return {entry.key for entry in COMPOSITIONS if entry.describes(materials, opening)}


def is_regular(materials: Mapping[str, Set[Point]], opening: Opening) -> bool:
    """Whether a flat door with no other pattern is Regular.

    A material that needs a matching hallway, such as TNT, has no name without one.
    """
    return len(opening.outline) == opening.width * opening.height and not any(
        materials.keys() == {entry.door} for entry in HALLWAY_PATTERNS
    )


UNDETECTED = frozenset(
    {
        "always_on_lamp",
        "carpet",
        "circle",
        "dual",
        "hidden_lamp",
        "inverted",
        "maizuma",
        "reversed",
        "slab_shifted",
        "staircase",
    }
)
"""Official door patterns the detector can't recognize yet."""
