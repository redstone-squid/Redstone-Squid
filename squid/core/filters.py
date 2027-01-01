"""Selection modes for multi-valued catalogue filters."""

from enum import StrEnum

type MeasurementBounds = tuple[tuple[str, float | None, float | None], ...]
"""Inclusive lower and upper bounds by catalogue measurement, applied to one build.

Only `speed` takes fractions. `speed`, `push_limit` and `pinhole_size` count only a flying machine's
movements that fit all three.
"""


class MatchMode(StrEnum):
    ANY = "any"
    ALL = "all"

    def groups[T](self, values: tuple[T, ...]) -> tuple[tuple[T, ...], ...]:
        """Every group must match at least one of its values."""
        if not values:
            return ()
        if self is MatchMode.ANY:
            return (values,)
        return tuple((value,) for value in values)


class SetMatchMode(StrEnum):
    """Compare a selection with the values on one candidate."""

    ANY = "any"
    ALL = "all"
    EXACT = "exact"

    def widened[T](self, chosen: tuple[T, ...]) -> tuple[tuple[T, ...], SetMatchMode]:
        """The selection and mode whose candidates show which values could still be chosen.

        Under ALL and EXACT a value can join if some candidate has it beside every chosen one.
        Under ANY it widens the results, so any candidate's value can.
        """
        return (() if self is SetMatchMode.ANY else chosen), SetMatchMode.ALL
