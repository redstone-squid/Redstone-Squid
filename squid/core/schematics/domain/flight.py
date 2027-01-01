"""How a flying machine moves."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from math import gcd
from typing import Literal

from squid.core.schematics.domain.values import Vector3

type FlightDirection = Literal["horizontal", "vertical", "diagonal"]
type LaunchAction = Literal["update", "power"]

MAX_LAUNCHES = 32
MAX_LAUNCH_STEPS = 256
MAX_LAUNCH_TICKS = 6000
"""FMDB gives up on a machine after this many game ticks."""
MAX_LAUNCH_DISTANCE = 1024


@dataclass(frozen=True, slots=True)
class LaunchStep:
    """One thing to do to a block to start a flying machine."""

    action: LaunchAction
    """`update` gives the block a block update. `power` powers it for `duration` game ticks."""
    tick: int
    """Game ticks since the launch began."""
    position: Vector3
    """Counted from the lowest corner of the machine's blocks, leaving out any empty space around them."""
    duration: int | None = None
    """Only for `power`. 0 turns the power off again within the same tick."""

    def __post_init__(self) -> None:
        if (self.action == "power") != (self.duration is not None):
            msg = "A launch step has a duration only if it powers a block."
            raise ValueError(msg)
        duration = self.duration or 0
        if self.tick < 0 or duration < 0 or self.tick + duration >= MAX_LAUNCH_TICKS:
            msg = f"A launch must end within {MAX_LAUNCH_TICKS} game ticks."
            raise ValueError(msg)
        if max(map(abs, self.position)) > MAX_LAUNCH_DISTANCE:
            msg = f"A launch step must be within {MAX_LAUNCH_DISTANCE} blocks of the machine."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class Launch:
    """One complete way to start a flying machine. Steps on the same tick run in this order."""

    steps: tuple[LaunchStep, ...]

    def __post_init__(self) -> None:
        if not 1 <= len(self.steps) <= MAX_LAUNCH_STEPS:
            msg = f"A launch needs 1 to {MAX_LAUNCH_STEPS} steps."
            raise ValueError(msg)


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
class FlightStart:
    """A way to start a flying machine and, if an engine has tried it, where the machine goes."""

    launch: Launch
    displacement: Vector3 | None


@dataclass(frozen=True, slots=True)
class EngineFlight:
    """What one engine saw. `modes` is empty if the machine didn't fly in that engine."""

    engine: str
    """FMDB's name for the engine, such as `Java 26.3 (dryhb C)`."""
    engine_version: str
    """A digest of the engine's code, or empty for the engine that FMDB does not version."""
    modes: tuple[MovementMode, ...]
    launches: tuple[Launch, ...] = ()
    """The launch that started each of `modes` soonest, in the same order. Empty if FMDB did not say."""

    def __post_init__(self) -> None:
        if self.launches and len(self.launches) != len(self.modes):
            msg = "An engine must report one launch for each movement."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class FlightDetection:
    """The movement modes of a flying machine, or a reason when the schematic is not one."""

    modes: tuple[MovementMode, ...] = ()
    """From the engine that FMDB trusts most for the machine's blocks and version."""
    engines: tuple[EngineFlight, ...] = ()
    """Every engine that could run the machine. They can disagree."""
    reason: str = ""


class Flight(StrEnum):
    """What a machine must be able to do to enter a category, in listing order and as titles word it.

    A machine enters every category it qualifies for, so a 2-way machine also competes with 1-way ones.
    """

    HORIZONTAL = "Horizontal"
    HORIZONTAL_2_WAY = "2-way Horizontal"
    HORIZONTAL_4_WAY = "4-way Horizontal"
    UPWARD = "Upward"
    DOWNWARD = "Downward"
    VERTICAL_2_WAY = "2-way Vertical"
    DIAGONAL = "Diagonal"
    DIAGONAL_2_WAY = "2-way Diagonal"

    @classmethod
    def paces(cls, modes: Iterable[MovementMode]) -> dict[Flight, Fraction]:
        """The machine's game ticks per block in each category it enters. Lower is faster.

        Where a category needs several directions, the slowest of them counts.
        """
        ways: dict[tuple[int, int, int], Fraction] = {}
        for mode in modes:
            x, y, z = mode.displacement
            step = gcd(x, y, z)
            way = x // step, y // step, z // step
            pace = Fraction(mode.cycle_time, abs(x) + abs(y) + abs(z))
            ways[way] = min(pace, ways.get(way, pace))

        found: dict[Flight, Fraction] = {}

        def enter(flight: Flight, pace: Fraction) -> None:
            found[flight] = min(pace, found.get(flight, pace))

        for way, pace in ways.items():
            x, y, z = way
            back = ways.get((-x, -y, -z))
            if sum(map(bool, way)) > 1:
                one_way, two_way = cls.DIAGONAL, cls.DIAGONAL_2_WAY
            elif y:
                one_way, two_way = cls.UPWARD if y > 0 else cls.DOWNWARD, cls.VERTICAL_2_WAY
            else:
                one_way, two_way = cls.HORIZONTAL, cls.HORIZONTAL_2_WAY
            enter(one_way, pace)
            if back is not None:
                enter(two_way, max(pace, back))
        compass = [ways.get(way) for way in ((1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1))]
        known = [pace for pace in compass if pace is not None]
        if len(known) == len(compass):
            enter(cls.HORIZONTAL_4_WAY, max(known))
        return found
