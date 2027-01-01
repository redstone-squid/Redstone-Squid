"""What a schematic's blocks say about a build: its restrictions and how many pistons it has."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Self

from squid.core.schematics.domain.doors.patterns import material_of
from squid.core.schematics.domain.layout import component_name
from squid.core.tags.domain.blocks import Forbids, NoEntities, OnlyWiring
from squid.core.tags.official import OFFICIAL_TAGS

_PISTONS = {"piston", "sticky_piston", "piston_head"}

_ADDED_IN = (
    ("1.21.0", ("crafter", "copper_bulb")),
    ("1.20.0", ("calibrated_sculk_sensor",)),
    ("1.19.0", ("sculk_sensor",)),
    ("1.17.0", ("lightning_rod",)),
    ("1.16.0", ("target",)),
    ("1.15.0", ("honey_block",)),
    ("1.14.0", ("lectern",)),
    ("1.11.0", ("observer",)),
    ("1.8.0", ("slime_block",)),
    (
        "1.5.0",
        (
            "comparator",
            "redstone_block",
            "hopper",
            "dropper",
            "daylight_detector",
            "trapped_chest",
            "activator_rail",
            "light_weighted_pressure_plate",
            "heavy_weighted_pressure_plate",
        ),
    ),
    ("1.3.1", ("tripwire_hook",)),
    ("1.2.1", ("redstone_lamp",)),
    ("Beta 1.7", ("piston", "sticky_piston")),
    ("Beta 1.3", ("repeater",)),
)
"""The Java release that added each component, newest first. Leaves out blocks an older one can stand in for.

Stored files keep the result, so raise `ANALYSIS_SCHEMA_VERSION` after a change here.
"""


@dataclass(frozen=True, slots=True)
class OldestRelease:
    """The first Java release that has every redstone component in a build.

    A build can still need a newer one, for example because pistons changed.
    """

    release: str
    """The number as the version catalogue writes it, such as `1.11.0` or `Beta 1.7`."""
    component: str
    """A component added in that release."""

    @classmethod
    def measure(cls, block_counts: Mapping[str, int] | None) -> Self | None:
        """Return None without block counts or when the components are older than the catalogue."""
        present = {component_name(state.partition("[")[0]) for state, count in (block_counts or {}).items() if count}
        for release, components in _ADDED_IN:
            for component in components:
                if component in present:
                    return cls(release, component)
        return None


@dataclass(frozen=True, slots=True)
class ComponentEvidence:
    """What the blocks say about official tags. A tag in neither field is undecided."""

    supported: tuple[str, ...]
    conflicts: dict[str, str]
    """A block that breaks each contradicted tag."""
    pistons: int | None = None
    """Normal and sticky pistons. None when some blocks are unknown, such as one that is mid-move."""

    @classmethod
    def measure(
        cls, block_counts: Mapping[str, int] | None, block_count: int, entity_count: int, kind: str
    ) -> ComponentEvidence:
        """Check the block rule of every tag for builds of `kind`. Missing counts cannot establish absence."""
        if not block_counts or block_count <= 0:
            return cls((), {})
        present: dict[str, str] = {}
        wiring = set[str]()
        controls = total = heads = bases = sticky = 0
        complete = True
        for state, count in block_counts.items():
            if count <= 0:
                continue
            total += count
            block, _, properties = state.partition("[")
            if not block.startswith("minecraft:"):
                complete = False
                continue
            name = block.removeprefix("minecraft:")
            present.setdefault(name, block)
            if name == "piston":
                bases += count
            if name == "sticky_piston":
                sticky += count
            if name == "piston_head":
                heads += count
            if name == "moving_piston":
                # The moved block is in block entity data, outside this inventory.
                complete = False
            if name in {"piston_head", "moving_piston"} and "type=sticky" in properties.rstrip("]").split(","):
                present.setdefault("sticky_piston", block)
            if name == "lever" or name.endswith("_button"):
                controls += count
            elif name not in _PISTONS and material_of(block) != "quartz_like":
                wiring.add(name)

        complete = complete and total == block_count
        supported: list[str] = []
        conflicts: dict[str, str] = {}
        for tag in OFFICIAL_TAGS:
            if not tag.blocks_decide(kind):
                continue
            match tag.blocks:
                case Forbids(blocks):
                    if (broken := next((block for name, block in present.items() if name in blocks), None)) is not None:
                        conflicts[tag.key] = broken
                        continue
                    # Name-only inventories cannot tell whether a detached piston head is sticky.
                    met = "sticky_piston" not in blocks or heads <= bases
                case OnlyWiring(blocks, distinctive):
                    met = entity_count == 0 and controls <= 1 and wiring <= blocks and bool(wiring & distinctive)
                case NoEntities():
                    # Counts cannot distinguish allowed items and falling blocks from other entities.
                    met = entity_count == 0
                case None:
                    continue
            if met and complete:
                supported.append(tag.key)
        return cls(tuple(supported), conflicts, bases + sticky if complete else None)
