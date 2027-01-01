"""Fit a pattern to the occupied cells of a hallway in its proposed closed state.

Imagine two adjacent 3 by 3 sheets along Z. To try a flat
panel at z=7, check the nine required positions at z=7. The sheet at z=8
doesn't enter that check. Trying z=8 gives a second match, and trying a
two-layer plug gives a third. Each match carries its own coordinates so
callers can see exactly what differs.

Each pattern specifies which cells must become occupied and which must stay
clear when the door closes. Everything outside both sets is unconstrained. Generate these
sets once in coordinates relative to the passage, then try the observed
depths as possible placements. Material checks happen after placement.
"""

from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from squid.core.builds.domain.door_patterns import Cell, Opening, Phase, Point
from squid.core.builds.domain.hallway_patterns import HallwaySlice, HallwayView
from squid.core.builds.domain.pattern_catalogue import (
    ARRANGEMENTS,
    FLAT,
    HALLWAY_PATTERNS,
    Arrangement,
    HallwayPattern,
    composition_keys,
    is_regular,
)
from squid.core.schematics.domain.doors.hallway import AXES, Hallway, PassageAxis, World
from squid.core.schematics.domain.values import Vector3


@dataclass(frozen=True, slots=True)
class PatternMatch:
    """One matching arrangement, with its exact blocks in schematic coordinates.

    Depth locates the reference sheet along the hallway axis. Facing gives
    the direction of increasing layer offsets (+1 or -1), or zero for a
    single sheet. A funnel's reference sheet contains its outer rim.
    """

    arrangement: str
    depth: int
    facing: int
    blocks: tuple[Vector3, ...]
    pattern_keys: tuple[str, ...]
    """Official patterns of the whole door. Empty when the arrangement has no name."""


def material_of(state: str) -> str:
    block = state.partition("[")[0]
    if not block.startswith("minecraft:"):
        return block
    name = block.removeprefix("minecraft:")
    if name in {"glass", "tinted_glass"} or name.endswith("_stained_glass"):
        return "glass"
    if name in {"sand", "red_sand", "gravel"} or name.endswith("_concrete_powder"):
        return "sand"
    if name in {"quartz_block", "smooth_quartz", "stone", "smooth_stone", "gold_block"} or name.endswith("_concrete"):
        return "quartz_like"
    if name in {"rail", "powered_rail", "detector_rail", "activator_rail"}:
        return "rail"
    return name


@dataclass(frozen=True, slots=True)
class DoorSlice:
    """A cross-section of the hallway that may hold the door, and what was seen there."""

    hallway: Hallway
    depth: int
    origin: Point
    section: HallwaySlice
    opened: World
    closed: World

    @classmethod
    def measure(cls, hallway: Hallway, depth: int, outline: set[Point], opened: World, closed: World) -> DoorSlice:
        """Size the opening here, since a tunnel can narrow along its length."""
        axis = AXES[hallway.axis]
        xs, ys = zip(*outline, strict=True)
        left, bottom = min(xs), min(ys)
        opening = Opening(
            max(xs) - left + 1, max(ys) - bottom + 1, frozenset((x - left, y - bottom) for x, y in outline)
        )

        def material(world: World, point: Point) -> str:
            return material_of(world.get(axis.position((point[0] + left, point[1] + bottom), depth), ""))

        frame = HallwaySlice.surround(opening.outline)
        ring = HallwaySlice.surround(frame) - opening.outline
        floor = [point for point in opening.outline if point[1] == 0 and hallway.axis != 1]
        section = HallwaySlice(
            opening,
            open_lining=frozenset(material(opened, point) for point in frame),
            closed_lining=frozenset(material(closed, point) for point in frame),
            open_ring=frozenset(material(opened, point) for point in ring),
            tracks=frozenset(point[0] for point in floor if material(opened, point) == "rail"),
        )
        return cls(hallway, depth, (left, bottom), section, opened, closed)

    @property
    def axis(self) -> PassageAxis:
        return AXES[self.hallway.axis]

    @property
    def opening(self) -> Opening:
        return self.section.opening

    def position(self, cell: Cell) -> Vector3:
        x, y, z = cell
        return self.axis.position((self.origin[0] + x, self.origin[1] + y), self.depth + z)

    def local(self, point: Point) -> Point:
        return point[0] - self.origin[0], point[1] - self.origin[1]

    def observe(self, phase: Phase, cell: Cell, material: str) -> bool | None:
        position = self.position(cell)
        if position not in self.hallway.interior:
            return None
        world = self.opened if phase == Phase.OPEN else self.closed
        if material == "air":
            return position not in world or (phase == Phase.OPEN and material_of(world[position]) == "rail")
        if material == "occupied":
            # An arm reaching into the passage moves the door blocks but isn't one.
            return position in world and material_of(world[position]) not in {"rail", "piston_head", "moving_piston"}
        return material_of(world.get(position, "")) == material

    def materials(self, blocks: Sequence[Vector3]) -> Mapping[str, set[Point]]:
        """List the columns each material fills, across every layer of the door."""
        columns: defaultdict[str, set[Point]] = defaultdict(set)
        for position in blocks:
            columns[material_of(self.closed[position])].add(self.local(self.axis.face(position)))
        return columns

    def place(
        self, arrangement: Arrangement, direction: int, occupied: set[Point]
    ) -> tuple[tuple[Vector3, ...], bool] | None:
        """Return the door blocks if the arrangement fits here, and whether an Iris was cut from it."""
        opening = self.opening
        pattern = arrangement.facing(direction)
        template = pattern.template_for(opening, {})
        center = opening.center
        # Only apply Iris when it changes the base shape. Onion and some
        # perforated patterns already have an empty center.
        iris = bool(center) and center.isdisjoint(occupied) and any(cell[:2] in center for cell in template.door_blocks)
        if iris:
            template = pattern.iris().template_for(opening, {})
            # Cutting the center from a small Funnel leaves one sheet, which is a plain Iris.
            if arrangement is not FLAT and len({z for _, _, z in template.door_blocks}) == 1:
                return None
        if not template.door_blocks or not template.match(self.observe).supported:
            return None
        if arrangement.gaps_stay_open:
            filled = {cell[:2] for cell in template.door_blocks}
            if not occupied.isdisjoint(opening.outline - filled):
                return None
        return tuple(sorted(self.position(cell) for cell in template.door_blocks)), iris


def matches(hallway: Hallway, observed: World, opened: World, closed: World) -> Iterator[PatternMatch]:
    """Try each occupied depth as the reference sheet of a possible door."""
    axis = AXES[hallway.axis]
    outlines: defaultdict[int, set[Point]] = defaultdict(set)
    for cell in hallway.interior:
        outlines[cell[axis.travel]].add(axis.face(cell))
    slices = {depth: DoorSlice.measure(hallway, depth, outline, opened, closed) for depth, outline in outlines.items()}
    sections = tuple(door.section for door in slices.values())
    occupied_columns = {axis.face(pos) for pos, state in observed.items() if material_of(state) != "rail"}

    # Each sheet is compared with many arrangements, so look at its surroundings once.
    surroundings: dict[int, list[HallwayPattern]] = {}
    layers: dict[int, tuple[tuple[Vector3, ...], bool]] = {}

    def name(
        door: DoorSlice, arrangement: Arrangement | None, blocks: Sequence[Vector3], iris: bool
    ) -> tuple[str, ...]:
        """Combine what every table says about these blocks. A thick door has no arrangement."""
        materials = door.materials(blocks)
        flat = arrangement is FLAT
        keys = composition_keys(materials, door.opening)
        keys.update(arrangement.keys if arrangement else ())
        keys.update(entry.key for entry in surroundings[door.depth] if entry.allows(materials, flat=flat))
        if iris:
            keys.add("iris")
        if flat and not keys and is_regular(materials, door.opening):
            keys.add("regular")
        return tuple(sorted(keys))

    for depth in sorted({cell[axis.travel] for cell in observed}):
        door = slices[depth]
        view = HallwayView(door.section, sections)
        surroundings[depth] = [entry for entry in HALLWAY_PATTERNS if entry.test(view)]
        occupied = {door.local(point) for point in occupied_columns}
        for arrangement in ARRANGEMENTS:
            if not arrangement.applies_to(door.opening):
                continue
            for facing in arrangement.facings:
                if (placed := door.place(arrangement, facing, occupied)) is None:
                    continue
                blocks, iris = placed
                if arrangement is FLAT:
                    layers[depth] = placed
                yield PatternMatch(arrangement.name, depth, facing, blocks, name(door, arrangement, blocks, iris))

    # Grow one plug from each possible front sheet. Starting from every sheet
    # retains the distinction between a thick door and a shallow door with extras.
    for front, (sheet, iris) in layers.items():
        thick = list(sheet)
        back = front + 1
        while back in layers and outlines[back] == outlines[front] and layers[back][1] == iris:
            thick.extend(layers[back][0])
            yield PatternMatch("layered", front, 1, tuple(sorted(thick)), name(slices[front], None, thick, iris))
            back += 1
