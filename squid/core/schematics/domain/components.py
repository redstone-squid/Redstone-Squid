"""Restrictions that a schematic's blocks support or contradict."""

from dataclasses import dataclass

from squid.core.schematics.domain.doors.patterns import material_of
from squid.core.schematics.domain.models import SchematicMetrics
from squid.core.tags.domain.blocks import Forbids, NoEntities, OnlyWiring
from squid.core.tags.official import OFFICIAL_TAGS

_PISTONS = {"piston", "sticky_piston", "piston_head"}


@dataclass(frozen=True, slots=True)
class ComponentEvidence:
    """What the blocks say about official tags. A tag in neither field is undecided."""

    supported: tuple[str, ...]
    conflicts: dict[str, str]
    """A block that breaks each contradicted tag."""

    @classmethod
    def measure(cls, metrics: SchematicMetrics, kind: str) -> ComponentEvidence:
        """Check the block rule of every tag for builds of `kind`. Missing counts cannot establish absence."""
        if not metrics.block_counts or metrics.block_count <= 0:
            return cls((), {})
        present: dict[str, str] = {}
        wiring = set[str]()
        controls = total = heads = bases = 0
        complete = True
        for state, count in metrics.block_counts.items():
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

        complete = complete and total == metrics.block_count
        supported: list[str] = []
        conflicts: dict[str, str] = {}
        for tag in OFFICIAL_TAGS:
            if tag.archived or kind not in tag.applies_to:
                continue
            match tag.blocks:
                case Forbids(blocks):
                    if (broken := next((block for name, block in present.items() if name in blocks), None)) is not None:
                        conflicts[tag.key] = broken
                        continue
                    # Name-only inventories cannot tell whether a detached piston head is sticky.
                    met = "sticky_piston" not in blocks or heads <= bases
                case OnlyWiring(blocks, distinctive):
                    met = (
                        metrics.entity_count == 0 and controls <= 1 and wiring <= blocks and bool(wiring & distinctive)
                    )
                case NoEntities():
                    # Counts cannot distinguish allowed items and falling blocks from other entities.
                    met = metrics.entity_count == 0
                case None:
                    continue
            if met and complete:
                supported.append(tag.key)
        return cls(tuple(supported), conflicts)
