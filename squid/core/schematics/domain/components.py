"""Component restrictions supported or contradicted by a schematic's inventory."""

from dataclasses import dataclass

from squid.core.schematics.domain.doors.patterns import material_of
from squid.core.schematics.domain.models import SchematicMetrics

_GRAVITY = {
    "sand",
    "red_sand",
    "gravel",
    "suspicious_sand",
    "suspicious_gravel",
    "dragon_egg",
    "anvil",
    "chipped_anvil",
    "damaged_anvil",
    "scaffolding",
    "pointed_dripstone",
}
_EXCLUDED = {
    "no_slime_blocks": {"slime_block"},
    "no_honey_blocks": {"honey_block"},
    "no_gravity_blocks": _GRAVITY,
    "no_sticky_pistons": {"sticky_piston", "slime_block", "honey_block"},
    "no_observers": {"observer"},
    "no_note_blocks": {"note_block"},
}
_WIRING = {
    "zomba": {"hopper", "dropper", "comparator"},
    "zombi": {"cauldron", "water_cauldron", "lava_cauldron", "powder_snow_cauldron", "comparator"},
    "torch_and_dust_only": {"redstone_wire", "redstone_torch", "redstone_wall_torch"},
    "redstone_block_only": {"redstone_block"},
}


@dataclass(frozen=True, slots=True)
class ComponentEvidence:
    supported: tuple[str, ...]
    conflicts: dict[str, str]

    @classmethod
    def measure(cls, metrics: SchematicMetrics) -> ComponentEvidence:
        """Check the captured selection. Missing counts cannot establish absence."""
        if not metrics.block_counts or metrics.block_count <= 0:
            return cls((), {})
        conflicts: dict[str, str] = {}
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
            if name == "piston":
                bases += count
            if name == "piston_head":
                heads += count
            if name == "moving_piston":
                # The moved block is in block entity data, outside this inventory.
                complete = False
            for key, excluded in _EXCLUDED.items():
                if name in excluded:
                    conflicts.setdefault(key, block)
            if name.endswith("_concrete_powder"):
                conflicts.setdefault("no_gravity_blocks", block)
            if name in {"piston_head", "moving_piston"} and "type=sticky" in properties.rstrip("]").split(","):
                conflicts.setdefault("no_sticky_pistons", block)
            if name == "lever" or name.endswith("_button"):
                controls += count
            elif name not in {"piston", "sticky_piston", "piston_head"} and material_of(block) != "quartz_like":
                wiring.add(name)

        if not complete or total != metrics.block_count:
            return cls((), conflicts)
        supported = [key for key in _EXCLUDED if key not in conflicts]
        # Name-only inventories cannot tell whether a detached piston head is sticky.
        if heads > bases and "no_sticky_pistons" in supported:
            supported.remove("no_sticky_pistons")
        # Counts cannot distinguish allowed items and falling blocks from other entities.
        if metrics.entity_count == 0:
            supported.append("no_entities")
            # Allow the single input device. A comparator alone cannot identify either family.
            if controls <= 1 and wiring - {"comparator"}:
                supported.extend(key for key, allowed in _WIRING.items() if wiring <= allowed)
        return cls(tuple(supported), conflicts)
