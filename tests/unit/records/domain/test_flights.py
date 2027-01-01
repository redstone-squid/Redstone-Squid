from fractions import Fraction

from squid.core.records.domain.flights import Flight
from squid.core.schematics.domain.flight import MovementMode


def test_a_machine_enters_every_category_it_can_fly_in_at_its_slowest_required_direction() -> None:
    def mode(x: int, y: int, z: int, cycle: int) -> MovementMode:
        return MovementMode((x, y, z), cycle)

    assert Flight.paces((mode(1, 0, 0, 10), mode(-2, 0, 0, 30), mode(0, 0, 1, 5), mode(0, 1, 0, 8))) == {
        Flight.HORIZONTAL: Fraction(5),
        Flight.HORIZONTAL_2_WAY: Fraction(15),
        Flight.UPWARD: Fraction(8),
    }
    assert Flight.paces((mode(-2, 0, 1, 12), mode(2, 0, -1, 15), mode(1, 0, 1, 20))) == {
        Flight.DIAGONAL: Fraction(4),
        Flight.DIAGONAL_2_WAY: Fraction(5),
    }
