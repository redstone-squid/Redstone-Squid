"""How a flying machine moves, as measured by FMDB's simulators."""

from dataclasses import dataclass

from squid.core.schematics.domain.values import Vector3


@dataclass(frozen=True, slots=True)
class MovementMode:
    """A movement a flying machine repeats forever, ending each cycle as the same blocks in another place."""

    displacement: Vector3
    cycle_time: int
    """Game ticks between repeats."""
    push_limit: int
    """The most blocks that one piston moves at once."""
    pinhole_size: int
    """How many cells of a wall across its path must be open for the machine to fit through."""


@dataclass(frozen=True, slots=True)
class EngineFlight:
    """What one engine saw. `modes` is empty if the machine didn't fly in that engine."""

    engine: str
    """FMDB's name for the engine, such as `Java 26.3 (dryhb C)`."""
    engine_version: str
    """A digest of the engine's code, or empty for the engine that FMDB does not version."""
    modes: tuple[MovementMode, ...]


@dataclass(frozen=True, slots=True)
class FlightDetection:
    """The movement modes of a flying machine, or a reason when the schematic is not one."""

    modes: tuple[MovementMode, ...] = ()
    """From the engine that FMDB trusts most for the machine's blocks and version."""
    engines: tuple[EngineFlight, ...] = ()
    """Every engine that could run the machine. They can disagree."""
    reason: str = ""
