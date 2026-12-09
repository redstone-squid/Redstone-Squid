"""Selection modes for multi-valued catalogue filters."""

from enum import StrEnum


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
