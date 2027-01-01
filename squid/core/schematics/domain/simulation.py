"""What a simulator was told to do and what it observed, whatever kind of build it ran.

Positions are those of the schematic file.
"""

from dataclasses import dataclass

from squid.core.schematics.domain.values import Vector3


@dataclass(frozen=True, slots=True)
class ControlUse:
    """One press of a lever or button, `tick` game ticks after the schematic is loaded."""

    tick: int
    position: Vector3


@dataclass(frozen=True, slots=True)
class Movement:
    """A block that a piston moved, landing `landed` game ticks after the run was last started."""

    source: Vector3
    target: Vector3
    landed: int
