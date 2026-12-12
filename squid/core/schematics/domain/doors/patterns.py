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

from squid.core.builds.domain.door_patterns import Cell, Opening, Phase, arrangements, door_compositions
from squid.core.schematics.domain.doors.hallway import AXES, Hallway, PassageAxis, Point, World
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
    compositions: tuple[str, ...]
    blocks: tuple[Vector3, ...]


def arrangement_matches(
    opening: Opening, origin: Point, hallway: Hallway, depth: int, opened: World, closed: World
) -> Iterator[PatternMatch]:
    """Bind the shared patterns to this slice and inspect both endpoints."""
    left, bottom = origin
    axis = AXES[hallway.axis]

    def position(cell: Cell) -> Vector3:
        x, y, z = cell
        return axis.position((left + x, bottom + y), depth + z)

    def observe(phase: Phase, cell: Cell, material: str) -> bool | None:
        pos = position(cell)
        if pos not in hallway.interior:
            return None
        world = opened if phase == Phase.OPEN else closed
        if material == "air":
            return pos not in world
        if material == "occupied":
            return pos in world
        return None

    for name, facing, pattern in arrangements(opening):
        template = pattern.template_for(opening, {})
        if template.door_blocks and template.match(observe).supported:
            occupied = tuple(sorted(position(cell) for cell in template.door_blocks))
            yield PatternMatch(name, depth, facing, compositions(closed, occupied, axis, opening, origin), occupied)


def compositions(
    observed: Mapping[Vector3, str], blocks: Sequence[Vector3], axis: PassageAxis, opening: Opening, origin: Point
) -> tuple[str, ...]:
    """Check materials across every layer of the placed door."""
    by_parity: tuple[set[str], set[str]] = (set(), set())
    columns: defaultdict[str, set[Point]] = defaultdict(set)
    for position in blocks:
        across, up = axis.face(position)
        block = observed[position].partition("[")[0]
        by_parity[(across + up) % 2].add(block)
        name = block.removeprefix("minecraft:")
        if not block.startswith("minecraft:"):
            material = block
        elif name in {"glass", "tinted_glass"} or name.endswith("_stained_glass"):
            material = "glass"
        elif name in {"sand", "red_sand", "gravel"} or name.endswith("_concrete_powder"):
            material = "sand"
        elif name in {"quartz_block", "smooth_quartz", "stone", "smooth_stone"} or name.endswith("_concrete"):
            # Confirm known quartz-like fillers. Other blocks need their own classification.
            material = "quartz_like"
        else:
            material = name
        columns[material].add((across - origin[0], up - origin[1]))

    result = []
    for key, rule in door_compositions(opening):
        selected = columns.get(rule.material)
        if not selected:
            continue
        if rule.columns is None:
            if len(columns) == 1:
                result.append(key)
        elif (
            len(columns) == 2
            and selected <= rule.columns
            and "quartz_like" in columns
            and columns["quartz_like"].isdisjoint(rule.columns)
        ):
            result.append(key)
    even, odd = by_parity
    if len(even) == len(odd) == 1 and even != odd:
        result.append("checkerboard")
    return tuple(result)


def matches(hallway: Hallway, observed: World, opened: World) -> Iterator[PatternMatch]:
    """Try each occupied depth as the reference sheet of a possible door.

    A tunnel can narrow along its length. Size the template to the opening
    at the proposed sheet, so a small plug can match where the tunnel narrows.
    """
    axis = AXES[hallway.axis]
    outlines: defaultdict[int, set[Point]] = defaultdict(set)
    for cell in hallway.interior:
        outlines[cell[axis.travel]].add(axis.face(cell))

    layers: dict[int, tuple[Vector3, ...]] = {}
    openings: dict[int, tuple[Opening, Point]] = {}
    for depth in sorted({cell[axis.travel] for cell in observed}):
        outline = outlines[depth]
        xs, ys = zip(*outline, strict=True)
        left, bottom = min(xs), min(ys)
        opening = Opening(
            max(xs) - left + 1,
            max(ys) - bottom + 1,
            frozenset((x - left, y - bottom) for x, y in outline),
        )
        openings[depth] = opening, (left, bottom)
        for match in arrangement_matches(opening, (left, bottom), hallway, depth, opened, observed):
            if match.arrangement == "flat":
                layers[depth] = match.blocks
            yield match

    # Grow one plug from each possible front sheet. Starting from every sheet
    # retains the distinction between a thick door and a shallow door with extras.
    for front, layer in layers.items():
        thick = list(layer)
        back = front + 1
        while back in layers and outlines[back] == outlines[front]:
            thick.extend(layers[back])
            yield PatternMatch(
                "layered", front, 1, compositions(observed, thick, axis, *openings[front]), tuple(sorted(thick))
            )
            back += 1
