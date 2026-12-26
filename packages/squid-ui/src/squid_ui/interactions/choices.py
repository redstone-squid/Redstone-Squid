"""Translate between a logical selection and a menu showing some of its keys."""

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SelectionWindow:
    """The keys a submission can replace, independent of the current selection."""

    visible: frozenset[str]

    def bounds(self, selected: Iterable[str], minimum: int, maximum: int) -> tuple[int, int]:
        """Reserve room for selections the menu cannot change."""
        count = sum(key not in self.visible for key in selected)
        return max(0, minimum - count), min(len(self.visible), maximum - count)

    def replace(self, previous: tuple[str, ...], values: tuple[str, ...]) -> tuple[str, ...] | None:
        """Keep existing picks in order and append new ones. Reject invalid submissions."""
        submitted = set(values)
        if len(submitted) != len(values) or not self.visible.issuperset(submitted):
            return None
        if not previous:
            return values
        kept = tuple(key for key in previous if key not in self.visible or key in submitted)
        added = submitted.difference(previous)
        return (*kept, *(key for key in values if key in added))
