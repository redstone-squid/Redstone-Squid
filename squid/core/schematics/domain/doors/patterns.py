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
from dataclasses import dataclass, replace
from math import prod

from squid.core.builds.domain.door_patterns import Cell, Opening, Phase, arrangements, door_compositions
from squid.core.builds.domain.hallway_patterns import HallwayPatterns, HallwaySlice
from squid.core.schematics.domain.doors.hallway import AXES, Hallway, PassageAxis, Point, World
from squid.core.schematics.domain.values import Vector3
from squid.core.tags.domain import TagSemanticKind
from squid.core.tags.official import OFFICIAL_TAGS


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
    hallway_patterns: tuple[str, ...] = ()
    modifiers: tuple[str, ...] = ()

    @property
    def pattern_keys(self) -> tuple[str, ...]:
        """Translate a placement into official patterns. Facing alone gives no reference front."""
        keys = {*self.compositions, *self.modifiers, *self.hallway_patterns}
        match self.arrangement:
            case "flat":
                # Regular is implicit alongside a named composition or modifier.
                if (
                    not keys
                    and self.blocks
                    and len(self.blocks) == prod(max(axis) - min(axis) + 1 for axis in zip(*self.blocks, strict=True))
                ):
                    keys.add("regular")
            case "layered":
                pass
            case "stepped_funnel":
                keys.add("funnel")
            case "vertical_bar":
                keys.update(("vertical", "bar"))
            case other:
                keys.add(other)
        return tuple(
            sorted(
                key
                for key in keys
                if (tag := OFFICIAL_TAGS.get(key)) and tag.kind is TagSemanticKind.PATTERN and not tag.archived
            )
        )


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


def arrangement_matches(
    opening: Opening,
    origin: Point,
    hallway: Hallway,
    depth: int,
    opened: World,
    closed: World,
    occupied_columns: set[Point],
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
            return pos not in world or (phase == Phase.OPEN and material_of(world[pos]) == "rail")
        if material == "occupied":
            # An arm reaching into the passage moves the door blocks but isn't one.
            return pos in world and material_of(world[pos]) not in {"rail", "piston_head", "moving_piston"}
        return material_of(world.get(pos, "")) == material

    center = opening.center
    clear_center = bool(center) and all((left + x, bottom + y) not in occupied_columns for x, y in center)
    for name, facing, pattern in arrangements(opening):
        template = pattern.template_for(opening, {})
        # Only apply Iris when it changes the base shape. Onion and some
        # perforated patterns already have an empty center.
        iris = clear_center and any(cell[:2] in center for cell in template.door_blocks)
        if iris:
            template = pattern.iris().template_for(opening, {})
            # Cutting the center from a small Funnel leaves one sheet, which is a plain Iris.
            if name != "flat" and len({z for _, _, z in template.door_blocks}) == 1:
                continue
        if template.door_blocks and template.match(observe).supported:
            occupied = tuple(sorted(position(cell) for cell in template.door_blocks))
            yield PatternMatch(
                name,
                depth,
                facing,
                compositions(closed, occupied, axis, opening, origin),
                occupied,
                modifiers=("iris",) if iris else (),
            )


def compositions(
    observed: Mapping[Vector3, str], blocks: Sequence[Vector3], axis: PassageAxis, opening: Opening, origin: Point
) -> tuple[str, ...]:
    """Check materials across every layer of the placed door."""
    columns: defaultdict[str, set[Point]] = defaultdict(set)
    for position in blocks:
        across, up = axis.face(position)
        material = material_of(observed[position])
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
    return tuple(result)


def matches(hallway: Hallway, observed: World, opened: World, closed: World) -> Iterator[PatternMatch]:
    """Try each occupied depth as the reference sheet of a possible door.

    A tunnel can narrow along its length. Size the template to the opening
    at the proposed sheet, so a small plug can match where the tunnel narrows.
    """
    axis = AXES[hallway.axis]
    outlines: defaultdict[int, set[Point]] = defaultdict(set)
    for cell in hallway.interior:
        outlines[cell[axis.travel]].add(axis.face(cell))

    layers: dict[int, PatternMatch] = {}
    openings: dict[int, tuple[Opening, Point]] = {}
    sections: dict[int, HallwaySlice] = {}
    for depth, outline in outlines.items():
        xs, ys = zip(*outline, strict=True)
        left, bottom = min(xs), min(ys)
        opening = Opening(
            max(xs) - left + 1,
            max(ys) - bottom + 1,
            frozenset((x - left, y - bottom) for x, y in outline),
        )
        openings[depth] = opening, (left, bottom)
        frame = HallwaySlice.surround(opening.outline)
        ring = HallwaySlice.surround(frame) - opening.outline

        def lining(
            world: World, points: frozenset[Point], depth: int = depth, left: int = left, bottom: int = bottom
        ) -> frozenset[str]:
            return frozenset(
                material_of(world.get(axis.position((x + left, y + bottom), depth), "")) for x, y in points
            )

        tracks = frozenset(
            x
            for x, y in opening.outline
            if y == 0
            and hallway.axis != 1
            and material_of(opened.get(axis.position((x + left, bottom), depth), "")) == "rail"
        )
        sections[depth] = HallwaySlice(
            opening, lining(opened, frame), lining(closed, frame), lining(opened, ring), tracks
        )

    occupied_columns = {axis.face(pos) for pos, state in observed.items() if material_of(state) != "rail"}
    profile = HallwayPatterns.measure(list(sections.values()))
    for depth in sorted({cell[axis.travel] for cell in observed}):
        opening, origin = openings[depth]
        for match in arrangement_matches(opening, origin, hallway, depth, opened, observed, occupied_columns):
            # A single layer of a solid door can resemble a perforated
            # one. Its gaps must stay open along the passage.
            if match.arrangement in {"sissy_bar", "checkerboard", "onion"}:
                filled = {axis.face(pos) for pos in match.blocks}
                if occupied_columns.intersection(outlines[depth] - filled):
                    continue
            if match.arrangement == "flat":
                layers[depth] = match
            yield replace(
                match,
                hallway_patterns=profile.for_door(
                    sections[depth], match.compositions, flat=match.arrangement == "flat"
                ),
            )

    # Grow one plug from each possible front sheet. Starting from every sheet
    # retains the distinction between a thick door and a shallow door with extras.
    for front, layer in layers.items():
        thick = list(layer.blocks)
        back = front + 1
        while back in layers and outlines[back] == outlines[front] and layers[back].modifiers == layer.modifiers:
            thick.extend(layers[back].blocks)
            materials = compositions(observed, thick, axis, *openings[front])
            yield PatternMatch(
                "layered",
                front,
                1,
                materials,
                tuple(sorted(thick)),
                profile.for_door(sections[front], materials, flat=False),
                layer.modifiers,
            )
            back += 1
