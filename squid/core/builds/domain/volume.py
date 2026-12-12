"""Door Rules §4.2 measurements across a complete cycle."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from math import ceil
from typing import Self

from squid.core.errors import JSONValue, ValidationError


@dataclass(frozen=True, slots=True)
class WiringVolume:
    """Cumulative wiring spans after the measurer has identified the qualifying parts.

    Blocks use inclusive coordinates. Required entity hitboxes use their actual outer
    faces, clipped to remove any part where a block can still be placed.
    """

    width: Fraction
    height: Fraction
    depth: Fraction

    @classmethod
    def from_cycle(cls, readings: Mapping[str, object]) -> Self:
        """Combine open, closed and intermediate boxes in the same coordinate system.

        Each line holds two opposite corners. Only the open state contributes hallway
        contents. A static mechanism can repeat the same bounds for all three phases.
        """
        lower: list[Fraction] = []
        upper: list[Fraction] = []
        for phase in ("open", "closed", "motion", "open_hallway", "entities"):
            lines = str(readings.get(phase) or "").strip().splitlines()
            if not lines and phase in {"open", "closed", "motion"}:
                raise ValidationError(phase)
            entity = phase == "entities"
            pattern = r"-?\d{1,9}(?:\.\d{1,12})?" if entity else r"-?\d{1,9}"
            for line in lines:
                tokens = line.replace(",", " ").split()
                if len(tokens) != 6 or not all(re.fullmatch(pattern, token) for token in tokens):
                    raise ValidationError(phase)
                points = [Fraction(token) for token in tokens]
                for axis, (a, b) in enumerate(zip(points[:3], points[3:], strict=True)):
                    start, end = min(a, b), max(a, b) + (0 if entity else 1)
                    if start == end:
                        raise ValidationError(phase)
                    if axis == len(lower):
                        lower.append(start)
                        upper.append(end)
                    else:
                        lower[axis] = min(lower[axis], start)
                        upper[axis] = max(upper[axis], end)
        return cls(*(high - low for low, high in zip(lower, upper, strict=True)))

    @property
    def volume(self) -> int:
        return ceil(self.width * self.height * self.depth)

    def answers(self) -> dict[str, JSONValue]:
        """Retain the exact volume when integer dimensions can only approximate a hitbox."""
        return {
            "capture_width": ceil(self.width),
            "capture_height": ceil(self.height),
            "capture_depth": ceil(self.depth),
            "dimensions_approximate": any(side.denominator != 1 for side in (self.width, self.height, self.depth)),
            "reported_volume": self.volume,
            "reported_volume_approximate": False,
        }
