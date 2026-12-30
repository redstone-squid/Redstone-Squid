"""What keeps a door of more than one size out of records."""

from enum import StrEnum

from squid.core.builds.domain.door_form import MultiSizeDoor, TileableDoor
from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion


class MissingDoorFact(StrEnum):
    """A fact a door lacks. Those that keep it out of the most records come first."""

    TILE = "tile"
    """The opening of one tile."""
    OPENING = "opening"
    """How its opening grows. Also when that is written in a way Squid can't use."""
    VOLUME = "volume"
    """The volume of one tile, or at each opening."""
    LIMITS = "limits"
    """Its smallest or largest size, or the sizes between them. Until then it competes at its smallest at most."""

    @classmethod
    def of(cls, door: MultiSizeDoor) -> tuple[MissingDoorFact, ...]:
        """What `door` lacks, most important first. One variant with a fact is enough."""
        if isinstance(door, TileableDoor):
            tile = door.tile
            lacking = {
                cls.TILE: tile is None or tile.opening is None,
                cls.VOLUME: tile is None or tile.size.volume[0] is None,
            }
        else:
            expansion = NormalizedExpansion.from_source(door.formulas) if door.formulas is not None else None
            variants = expansion.variants if expansion is not None else ()
            usable = [variant for variant in variants if variant.inverse is not None and variant.domain_valid]
            lacking = {
                cls.OPENING: not usable,
                cls.VOLUME: all(variant.volume is None for variant in usable or variants),
                cls.LIMITS: expansion is not None and not expansion.limits_known,
            }
        return tuple(need for need in cls if lacking.get(need))
