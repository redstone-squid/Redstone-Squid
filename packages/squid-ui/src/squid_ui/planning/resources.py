"""Count the resources a layout consumes and compare them with target limits.

A resource axis is one independently limited quantity, such as characters or buttons.
ResourceCost records how much a layout uses on each axis; TargetLimits supplies the
corresponding capacities. Keeping these quantities separate prevents spare text space
from making a layout appear to fit when it still contains too many components.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Protocol, Self

from squid_ui.errors import LayoutInvariantError
from squid_ui.target_types import Axis


@dataclass(frozen=True, slots=True)
class ResourceCost:
    """Nonnegative costs by resource axis, copied into an immutable mapping.

    Zero entries are omitted and missing axes read as zero. Capacity checks only
    inspect axes present in the supplied capacity mapping.
    """

    values: Mapping[Axis, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        values = {name: value for name, value in self.values.items() if value}
        if len(values) > 1:
            values = dict(sorted(values.items()))
        for name, value in values.items():
            if value < 0:
                message = f"resource {name!r} cannot cost {value}"
                raise LayoutInvariantError(message)
        object.__setattr__(self, "values", MappingProxyType(values))

    def get(self, name: Axis) -> int:
        return self.values.get(name, 0)

    @property
    def axes(self) -> tuple[Axis, ...]:
        return tuple(self.values)

    def __add__(self, other: ResourceCost) -> ResourceCost:
        if not isinstance(other, ResourceCost):
            return NotImplemented
        if not other.values:
            return self
        if not self.values:
            return other
        merged = dict(self.values)
        for name, value in other.values.items():
            merged[name] = merged.get(name, 0) + value
        return ResourceCost(merged)

    def within(self, capacities: Mapping[Axis, int]) -> bool:
        return not any(self.over(capacities))

    def over(self, capacities: Mapping[Axis, int]) -> Iterator[tuple[Axis, int, int]]:
        for name, capacity in sorted(capacities.items()):
            spent = self.get(name)
            if spent > capacity:
                yield name, spent, capacity

    def cheaper_anywhere(self, other: ResourceCost) -> bool:
        return any(self.get(name) < other.get(name) for name in {*self.values, *other.values})


EMPTY_COST = ResourceCost()


class TargetLimits(Protocol):
    """The small limits surface shared by every planning target."""

    @property
    def capacities(self) -> Mapping[Axis, int]: ...

    def with_capacities(self, reductions: Mapping[Axis, int]) -> Self: ...

    def digest(self) -> tuple[tuple[str, object], ...]: ...


@dataclass(frozen=True, slots=True)
class ResourceIdentity:
    """Identify a live resource by kind and key from planning through delivery.

    The attachment kind holds an Asset whose key matches the identity.
    """

    kind: str
    key: str


__all__ = ["EMPTY_COST", "ResourceCost", "ResourceIdentity", "TargetLimits"]
