"""The redstone in a schematic, written so that two copies of a mechanism compare equal."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Self

from squid.core.schematics.domain.values import Vector3

_COPPER_STAGES = ("waxed_", "exposed_", "weathered_", "oxidized_")
_COMPONENTS = frozenset(
    {
        "activator_rail",
        "calibrated_sculk_sensor",
        "comparator",
        "copper_bulb",
        "crafter",
        "daylight_detector",
        "detector_rail",
        "dispenser",
        "dropper",
        "heavy_weighted_pressure_plate",
        "honey_block",
        "hopper",
        "lectern",
        "lever",
        "light_weighted_pressure_plate",
        "lightning_rod",
        "note_block",
        "observer",
        "piston",
        "powered_rail",
        "redstone_block",
        "redstone_lamp",
        "redstone_torch",
        "redstone_wire",
        "repeater",
        "sculk_sensor",
        "slime_block",
        "sticky_piston",
        "target",
        "trapped_chest",
        "tripwire",
        "tripwire_hook",
    }
)
_SETTINGS = ("delay", "face", "facing", "mode")
"""The properties a builder chooses. Others, such as power, change as the build runs."""

_TURNED = {"north": "east", "east": "south", "south": "west", "west": "north"}
_MIRRORED = {"east": "west", "west": "east"}


def component_name(block: str) -> str | None:
    """The kind of redstone component a block ID is, or None for any other block.

    Variants that behave alike share a name: wall torches, copper at any stage, and buttons of any material.
    """
    namespace, _, name = block.partition(":")
    if namespace != "minecraft":
        return None
    if name.endswith("_button"):
        return "button"
    if name == "redstone_wall_torch":
        return "redstone_torch"
    for stage in _COPPER_STAGES:
        name = name.removeprefix(stage)
    if name.endswith("_pressure_plate") and not name.endswith("_weighted_pressure_plate"):
        return "pressure_plate"
    return name if name in _COMPONENTS else None


@dataclass(frozen=True, slots=True)
class ComponentLayout:
    """Where each redstone component is and how it is set, without the blocks around it.

    Every copy of a mechanism has the same layout, however it was turned, mirrored or moved, and
    whatever it was built from. A piston door saved open still differs from the same door saved
    closed, because the blocks it moves can be components.
    """

    parts: dict[str, tuple[Vector3, ...]]
    """Sorted positions of each component, by name and settings, such as `repeater[delay=2,facing=east]`."""

    @classmethod
    def from_blocks(cls, blocks: Iterable[tuple[str, Mapping[str, str], Vector3]]) -> Self:
        """Read block IDs, their properties and their positions."""
        components = [
            (name, {key: properties[key] for key in _SETTINGS if key in properties}, position)
            for block, properties, position in blocks
            if (name := component_name(block)) is not None
        ]
        if not components:
            return cls({})
        layouts: list[list[tuple[str, tuple[Vector3, ...]]]] = []
        for mirrored in (False, True):
            for turns in range(4):
                placed: dict[str, list[Vector3]] = {}
                for name, settings, (x, y, z) in components:
                    facing = settings.get("facing")
                    if mirrored:
                        x = -x
                        facing = _MIRRORED.get(facing, facing) if facing else None
                    for _ in range(turns):
                        x, z = -z, x
                        facing = _TURNED.get(facing, facing) if facing else None
                    chosen = {**settings, "facing": facing} if facing else settings
                    state = ",".join(f"{key}={value}" for key, value in chosen.items())
                    placed.setdefault(f"{name}[{state}]" if state else name, []).append((x, y, z))
                low_x, low_y, low_z = (
                    min(position[axis] for positions in placed.values() for position in positions) for axis in range(3)
                )
                layouts.append(
                    [
                        (state, tuple(sorted((x - low_x, y - low_y, z - low_z) for x, y, z in placed[state])))
                        for state in sorted(placed)
                    ]
                )
        # Any fixed choice among the eight works, as long as every copy makes the same one.
        return cls(dict(min(layouts)))
