"""What an expandable or tileable door is at one opening, and which openings it can be built at."""

from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from itertools import product
from typing import Self

from squid.core.builds.domain.door_form import DoorScaling, TileableDoor
from squid.core.builds.domain.expandable_size import AdjustableAxis, FixedAxis, OpeningAxis, read_axis
from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion, PointConfiguration, PointStatus
from squid.core.builds.domain.opening_filter import DoorOpeningFilter
from squid.core.builds.domain.openings import Opening

_SAMPLES = {1: 256, 2: 40}
"""How many values of each parameter to try, by the number of parameters. Doors with more try `_FEWEST_SAMPLES`."""
_FEWEST_SAMPLES = 12
_TIMINGS = (
    "opening_time",
    "visible_opening_time",
    "closing_time",
    "visible_closing_time",
    "opening_reset_time",
    "closing_reset_time",
)
"""The fields of `DoorAtOpening` in the order of `PointConfiguration.timing_variants`."""


@dataclass(frozen=True, slots=True)
class DoorAtOpening:
    """An expandable door built at one opening, calculated from its formulas.

    Timings are game ticks in the door's own timing convention. When several variants fit the
    opening these are the smallest one's.
    """

    opening: Opening
    supported: bool
    """False when the door might reach this opening but its limits aren't known, so nothing else is."""
    volume: int | None = None
    opening_time: int | None = None
    visible_opening_time: int | None = None
    closing_time: int | None = None
    visible_closing_time: int | None = None
    opening_reset_time: int | None = None
    closing_reset_time: int | None = None
    variant: str | None = None
    """The variant's name, when the door has more than one."""

    @classmethod
    def from_formulas(cls, formulas: DoorParameterization, opening: Opening, *, flippable: bool = False) -> Self | None:
        """The door at `opening`, or with `flippable`, turned on its side; None when it can't be built there."""
        width, height, depth = opening
        ways = [opening, (height, width, depth)] if flippable and width != height else [opening]
        expansion = NormalizedExpansion.from_source(formulas)
        points = [expansion.evaluate(way) for way in ways]
        fitting = [c for point in points for c in point.configurations if c.status is PointStatus.SUPPORTED]
        if not fitting:
            return cls(opening, supported=False) if any(point.competes for point in points) else None

        def size(configuration: PointConfiguration) -> tuple[bool, int]:
            return configuration.volume is None, configuration.volume or 0

        smallest = min(fitting, key=size)
        # The first set of timings is the main one.
        timings = dict(zip(_TIMINGS, next(iter(smallest.timing_variants), ()), strict=False))
        label = formulas.branches[smallest.branch_index].label if len(formulas.branches) > 1 else None
        return cls(opening, supported=True, volume=smallest.volume, variant=label, **timings)


@lru_cache(maxsize=2048)
def sample_openings(formulas: DoorParameterization) -> tuple[Opening, ...]:
    """Openings the door is known to support, from the smallest parameters up.

    A door that grows without limit has endless openings, so this stops after 256 for one that
    grows one way, and after 40 along each for one that grows two ways.
    """
    expansion = NormalizedExpansion.from_source(formulas)
    count = _SAMPLES.get(len(formulas.parameters), _FEWEST_SAMPLES)
    ranges = [
        range(parameter.minimum, parameter.minimum + count) if parameter.minimum is not None else range(0)
        for parameter in formulas.parameters
    ]
    openings = (
        opening
        for values in product(*ranges)
        for branch in expansion.branches
        if (opening := branch.opening_at(expansion.source.parameters, values)) is not None
    )
    return tuple(dict.fromkeys(openings))


@dataclass(frozen=True, slots=True)
class DoorFamily:
    """An expandable or tileable door that matches an opening filter."""

    build_id: int
    chosen: DoorAtOpening | None = None
    """The door at the filter's one opening, when it names one and the door expands."""

    @classmethod
    def match(
        cls, build_id: int, door: DoorScaling, wanted: DoorOpeningFilter, *, flippable: bool, tiles: bool
    ) -> Self | None:
        """`door` if it can be built at an opening `wanted` keeps, or None.

        A tile's opening isn't the door's, so tileable doors match only with `tiles`.
        """
        if isinstance(door, TileableDoor):
            opening = door.tile.opening if door.tile is not None else None
            return cls(build_id) if tiles and opening is not None and wanted.contains(opening) else None
        if door.formulas is None:
            return None
        chosen = wanted.chosen
        if chosen is not None and (at := DoorAtOpening.from_formulas(door.formulas, chosen, flippable=flippable)):
            return cls(build_id, at)
        one_deep = all(branch.opening_depth in (None, "1") for branch in door.formulas.branches)
        if chosen is not None and (one_deep or wanted.exact is not None):
            return None
        found = next(
            (opening for opening in sample_openings(door.formulas) if wanted.contains(opening, flippable=flippable)),
            None,
        )
        if found is None:
            return None
        return cls(build_id, None if chosen is None else DoorAtOpening.from_formulas(door.formulas, found))


@dataclass(frozen=True, slots=True)
class OpeningAxisRange:
    """One side of the openings a door supports, in blocks.

    A fixed side has equal limits. A side that follows an expression, such as `2n+1`, has only `formula`.
    """

    formula: str
    minimum: int | None = None
    maximum: int | None = None
    unbounded: bool = False
    """Whether the side is known to have no maximum. A null maximum otherwise isn't known."""
    step: int | None = None

    @classmethod
    def read(cls, formulas: DoorParameterization, axis: OpeningAxis) -> Self | None:
        """How the door sizes `axis`, or None when nobody says or its variants differ."""
        match read_axis(formulas, axis):
            case FixedAxis(size=int(size)):
                return cls(str(size), size, size)
            case AdjustableAxis() as side:
                return cls(side.parameter, side.minimum, side.maximum, side.maximum_kind == "unbounded", side.step)
            case _:
                stated = {getattr(branch, f"opening_{axis}") for branch in formulas.branches}
                formula = stated.pop() if len(stated) == 1 else None
                return cls(formula) if formula is not None else None


@dataclass(frozen=True, slots=True)
class OpeningCheck:
    """Whether a door can be built at an opening, and what it measures there."""

    opening: Opening | None
    """The opening checked. Null when none was asked for and the door's formulas give none to start from."""
    at: DoorAtOpening | None = None
    """Null when the door can't be built there."""
    nearest: tuple[Opening, ...] = ()
    """The closest smaller and larger openings the door supports, when it can't be built at this one."""

    @classmethod
    def of(cls, formulas: DoorParameterization, opening: Opening | None, *, example: Opening | None) -> Self:
        """Check `opening`, or without one the door's `example`, or else its smallest supported opening."""
        supported = sample_openings(formulas)
        if opening is None:
            shown = DoorAtOpening.from_formulas(formulas, example) if example is not None else None
            opening = example if shown is not None else next(iter(supported), None)
        if opening is None:
            return cls(None)
        at = DoorAtOpening.from_formulas(formulas, opening)
        return cls(opening, at, () if at is not None else tuple(cls._around(opening, supported)))

    @staticmethod
    def _around(opening: Opening, supported: tuple[Opening, ...]) -> Iterator[Opening]:
        def distance(other: Opening) -> int:
            return sum(abs(a - b) for a, b in zip(opening, other, strict=True))

        smaller = [other for other in supported if sum(other) < sum(opening)]
        larger = [other for other in supported if sum(other) >= sum(opening)]
        for side in (smaller, larger):
            if side:
                yield min(side, key=distance)
