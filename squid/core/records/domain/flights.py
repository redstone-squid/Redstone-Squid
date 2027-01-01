"""The directions that flying machines compete in."""

from collections.abc import Iterable
from enum import StrEnum
from fractions import Fraction
from math import gcd

from squid.core.schematics.domain.flight import MovementMode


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
