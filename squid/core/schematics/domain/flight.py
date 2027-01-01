"""How a flying machine moves."""

from dataclasses import dataclass
from typing import Literal

from squid.core.schematics.domain.values import Vector3

type FlightDirection = Literal["horizontal", "vertical", "diagonal"]


@dataclass(frozen=True, slots=True)
class MovementMode:
    """A movement a flying machine repeats forever, ending each cycle as the same blocks in another place."""

    displacement: Vector3
    cycle_time: int
    """Game ticks between repeats."""
    push_limit: int | None = None
    """The most blocks that one piston moves at once."""
    pinhole_size: int | None = None
    """How many cells of a wall across its path must be open for the machine to fit through."""

    def __post_init__(self) -> None:
        if not any(self.displacement) or max(map(abs, self.displacement)) >= 1 << 31:
            msg = "A flying machine must move by a whole number of blocks each cycle."
            raise ValueError(msg)
        if self.cycle_time < 1 or any(fact is not None and fact < 1 for fact in (self.push_limit, self.pinhole_size)):
            msg = "A movement's cycle, push limit and pinhole size must be at least 1."
            raise ValueError(msg)

    @property
    def speed(self) -> float:
        """Blocks per second. Diagonal movement counts the blocks along each axis, as FMDB does."""
        return 20 * sum(map(abs, self.displacement)) / self.cycle_time

    @property
    def direction(self) -> FlightDirection:
        x, y, z = map(bool, self.displacement)
        if x + y + z > 1:
            return "diagonal"
        return "vertical" if y else "horizontal"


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
