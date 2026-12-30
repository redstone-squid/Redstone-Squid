"""What an expandable or tileable door is at one opening, and which openings it can be built at."""

from collections.abc import Iterator
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import islice, product
from math import prod
from typing import Self

from squid.core.builds.domain.door_form import DoorScaling, TileableDoor
from squid.core.builds.domain.expandable_size import AdjustableAxis, FixedAxis, OpeningAxis, read_axis
from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.domain.expansion_evaluation import DoorConfiguration, NormalizedExpansion, PointStatus
from squid.core.builds.domain.expansion_math import ExpressionError
from squid.core.builds.domain.opening_filter import ANY_DOOR_OPENING, DoorOpeningFilter
from squid.core.builds.domain.openings import Opening, OpeningGrid, OpeningGridError

_MOST_GRIDS = 128
_MOST_TRIED = 256
"""How many openings to try when a door's formulas or conditions don't say directly which it supports."""
_TIMINGS = (
    "opening_time",
    "visible_opening_time",
    "closing_time",
    "visible_closing_time",
    "opening_reset_time",
    "closing_reset_time",
)
"""The fields of `DoorAtOpening` in the order of `DoorConfiguration.timing_variants`."""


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
        fitting = [c for point in points for c in point.configurations if c.membership is PointStatus.SUPPORTED]
        if not fitting:
            return cls(opening, supported=False) if any(point.competes for point in points) else None

        def size(configuration: DoorConfiguration) -> tuple[bool, int]:
            return configuration.volume is None, configuration.volume or 0

        smallest = min(fitting, key=size)
        # The first set of timings is the main one.
        timings = dict(zip(_TIMINGS, next(iter(smallest.timing_variants), ()), strict=False))
        assert smallest.branch_index is not None
        label = formulas.branches[smallest.branch_index].label if len(formulas.branches) > 1 else None
        return cls(opening, supported=True, volume=smallest.volume, variant=label, **timings)


@dataclass(frozen=True, slots=True)
class SupportedOpenings:
    """The openings an expandable door is known to support."""

    expansion: NormalizedExpansion
    grids: tuple[OpeningGrid, ...]
    """The door supports every opening in these."""
    restricted: tuple[OpeningGrid, ...]
    """The door supports only some openings in these, as when its formulas need `n` to be odd or above 7."""
    tried: tuple[Opening, ...]
    """The smallest openings of the variants that aren't in `grids`."""

    @classmethod
    def of(cls, formulas: DoorParameterization) -> Self:
        # Pydantic generates the hash of this frozen document at runtime.
        return cls._search(formulas)  # pyright: ignore[reportArgumentType]

    @classmethod
    @lru_cache(maxsize=2048)
    def _search(cls, formulas: DoorParameterization) -> Self:
        expansion = NormalizedExpansion.from_source(NormalizedExpansion.from_source(formulas).settled())
        parameters = expansion.source.parameters
        grids: list[OpeningGrid] = []
        restricted: list[OpeningGrid] = []
        tried: list[Opening] = []
        for branch in expansion.branches:
            if branch.inverse is None or not branch.domain_valid or any(p.minimum is None for p in parameters):
                continue
            try:
                found = branch.opening_grids(parameters, most=_MOST_GRIDS)
            except OpeningGridError, ExpressionError:
                # Formulas that map back from an opening have at most three parameters.
                side = {1: _MOST_TRIED, 2: 40}.get(len(parameters), 12)
                values = product(*(range(p.minimum or 0, (p.minimum or 0) + side) for p in parameters))
                openings = (branch.opening_at(parameters, value) for value in values)
                tried.extend(opening for opening in openings if opening is not None)
                continue
            (grids if branch.domain is None else restricted).extend(found)
        result = cls(expansion, tuple(grids), tuple(restricted), tuple(tried))
        nearby = (opening for grid in restricted for opening in result._among(grid, ANY_DOOR_OPENING))
        return replace(result, tried=(*tried, *nearby))

    def first(self, wanted: DoorOpeningFilter = ANY_DOOR_OPENING, *, flippable: bool = False) -> Opening | None:
        """A small opening that `wanted` keeps, or None. With `flippable`, the door may lie on its side."""
        matches = [opening for opening in self.tried if wanted.contains(opening, flippable=flippable)][:1]
        for turned in (False, True) if flippable else (False,):
            for grids, limited in ((self.grids, False), (self.restricted, True)):
                for grid in grids:
                    overlap = wanted.overlap(grid.flipped() if turned else grid)
                    if overlap is None:
                        continue
                    own = overlap.flipped() if turned else overlap
                    if not limited:
                        matches.append(own.origin)
                    else:
                        matches.extend(islice(self._among(own, wanted, flippable=flippable), 1))
        return min(matches, key=prod, default=None)

    def around(self, opening: Opening) -> tuple[Opening, ...]:
        """The closest smaller and larger openings to one the door doesn't support."""
        pairs = [grid.around(opening) for grid in self.grids]
        below = [*(pair[0] for pair in pairs), *self.tried]
        above = [*(pair[1] for pair in pairs), *self.tried]
        if not below:
            return ()

        def distance(other: Opening) -> int:
            return sum(abs(a - b) for a, b in zip(opening, other, strict=True))

        def fits(inner: Opening, outer: Opening) -> bool:
            return all(a <= b for a, b in zip(inner, outer, strict=True))

        smaller = min(below, key=lambda other: (not fits(other, opening), distance(other)))
        larger = min(above, key=lambda other: (not fits(opening, other), distance(other)))
        return tuple(dict.fromkeys((smaller, larger)))

    def _among(self, grid: OpeningGrid, wanted: DoorOpeningFilter, *, flippable: bool = False) -> Iterator[Opening]:
        """The supported openings that `wanted` keeps among the first few of `grid`."""
        for opening in islice(grid.openings(), _MOST_TRIED):
            if wanted.contains(opening, flippable=flippable) and any(
                configuration.membership is PointStatus.SUPPORTED
                for configuration in self.expansion.evaluate(opening).configurations
            ):
                yield opening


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
        found = SupportedOpenings.of(door.formulas).first(wanted, flippable=flippable)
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
        supported = SupportedOpenings.of(formulas)
        if opening is None:
            shown = DoorAtOpening.from_formulas(formulas, example) if example is not None else None
            opening = example if shown is not None else supported.first()
        if opening is None:
            return cls(None)
        at = DoorAtOpening.from_formulas(formulas, opening)
        return cls(opening, at, () if at is not None else supported.around(opening))
