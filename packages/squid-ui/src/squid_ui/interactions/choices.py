"""Translate between a logical selection and a menu showing some of its keys."""

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SelectionWindow:
    """The keys a submission can replace and the selections outside that scope."""

    visible: frozenset[str]
    retained: tuple[str, ...]

    @classmethod
    def capture(cls, visible: Iterable[str], selected: Iterable[str]) -> SelectionWindow:
        keys = frozenset(visible)
        return cls(keys, tuple(key for key in selected if key not in keys))

    def bounds(self, minimum: int, maximum: int) -> tuple[int, int]:
        """Reserve room for selections the menu cannot change."""
        count = len(self.retained)
        return max(0, minimum - count), min(len(self.visible), maximum - count)

    def replace(self, values: tuple[str, ...]) -> tuple[str, ...] | None:
        """Reject a submission containing duplicate or out-of-window keys."""
        if len(set(values)) != len(values) or not self.visible.issuperset(values):
            return None
        return (*self.retained, *values)
