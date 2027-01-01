"""Record category identities."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Self, cast

from squid.core.builds.domain import (
    EXTENDER_DIRECTIONS,
    STORED_DOOR_ORIENTATIONS,
    BuildListFilters,
    DoorOpeningFilter,
    DoorOrientation,
    ExtenderDirectionLiteral,
    StoredDoorOrientation,
)
from squid.core.builds.domain.models import BuildKind
from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.filters import SetMatchMode
from squid.core.schematics.domain.flight import Flight
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class DoorShape:
    size: str
    orientation: str
    pattern_ids: tuple[int, ...] = ()

    @classmethod
    def at_opening(cls, opening: tuple[int, int, int], orientation: str, pattern_ids: tuple[int, ...]) -> Self:
        width, height, depth = opening
        size = f"{width}x{height}" + (f"x{depth}" if depth != 1 else "")
        return cls(size, orientation, pattern_ids)

    @property
    def opening(self) -> tuple[int, int, int] | None:
        axes = self.size.split("x")
        if len(axes) not in (2, 3) or not all(axis.isdecimal() for axis in axes):
            return None
        return int(axes[0]), int(axes[1]), int(axes[2]) if len(axes) == 3 else 1


@dataclass(frozen=True, slots=True)
class ExtenderShape:
    length: int | None
    orientation: str
    pattern_ids: tuple[int, ...] = ()
    pattern_names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PatternShape:
    """An entrance at one opening, or a utility with a specific function."""

    pattern_ids: tuple[int, ...]
    opening: tuple[int, int, int] | None = None

    @property
    def kind(self) -> BuildKind:
        return BuildKind.ENTRANCE if self.opening else BuildKind.UTILITY

    @property
    def orientation(self) -> str:
        # Neither kind has a direction. The storage key uses a non-null orientation.
        return ""

    @property
    def size(self) -> str | None:
        if self.opening is None:
            return None
        width, height, depth = self.opening
        return f"{width}x{height}" + (f"x{depth}" if depth != 1 else "")


@dataclass(frozen=True, slots=True)
class FlightShape:
    """The directions a flying machine must be able to fly in."""

    flight: Flight

    @property
    def orientation(self) -> str:
        return self.flight.value

    @property
    def pattern_ids(self) -> tuple[int, ...]:
        # Flying machines have no patterns. The storage key uses a non-null list.
        return ()


type CategoryShape = DoorShape | ExtenderShape | PatternShape | FlightShape


@dataclass(frozen=True, slots=True)
class CategorySearch:
    """The listing filters of one record category, for links to its builds and records.

    Its contenders carry exactly the category's patterns and at least its restrictions, so a
    build with one more restriction is listed; its records have exactly both. `version_id`
    narrows to a release record's.
    """

    category: BuildKind
    edition: Edition
    opening: str | None = None
    door_orientation: DoorOrientation | None = None
    extender_direction: ExtenderDirectionLiteral | None = None
    length: int | None = None
    flight: Flight | None = None
    pattern_slug: tuple[str, ...] = ()
    pattern_match: SetMatchMode = SetMatchMode.EXACT
    restriction_slug: tuple[str, ...] = ()
    version_id: int | None = None

    @property
    def filters(self) -> BuildListFilters:
        return BuildListFilters(
            categories=(self.category,),
            version_ids=() if self.version_id is None else (self.version_id,),
            door_opening=DoorOpeningFilter.parse(self.opening or ""),
            edition=self.edition,
            door_orientations=() if self.door_orientation is None else (self.door_orientation,),
            extender_directions=() if self.extender_direction is None else (self.extender_direction,),
            flight=self.flight,
            pattern_slugs=self.pattern_slug,
            pattern_match=self.pattern_match,
            restriction_slugs=self.restriction_slug,
            measurements=() if self.length is None else (("length", self.length, self.length),),
        )


@dataclass(frozen=True, slots=True)
class CategoryIdentity:
    """A stable category identity shared by qualifying builds.

    Callers provide sorted type IDs, restriction IDs and values, so equal categories compare equal.
    Identities sort in an arbitrary but stable order, for deterministic batches.
    """

    shape: CategoryShape
    restriction_ids: tuple[int, ...] = ()
    restriction_values: tuple[tuple[int, str, str], ...] = ()
    edition: Edition = "Java"

    @property
    def kind(self) -> BuildKind:
        if isinstance(self.shape, PatternShape):
            return self.shape.kind
        if isinstance(self.shape, FlightShape):
            return BuildKind.FLYING_MACHINE
        return BuildKind.DOOR if isinstance(self.shape, DoorShape) else BuildKind.EXTENDER

    @property
    def length(self) -> int | None:
        """An extender's length; null for doors and extenders of unknown length."""
        return self.shape.length if isinstance(self.shape, ExtenderShape) else None

    def __lt__(self, other: Self) -> bool:
        return self._sort_key() < other._sort_key()

    def _sort_key(self) -> tuple[object, ...]:
        # Field-wise dataclass ordering would compare a door with an extender, or a null length with a number.
        shape = self.shape
        if isinstance(shape, DoorShape):
            fields: tuple[object, ...] = (shape.size, shape.orientation, shape.pattern_ids)
        elif isinstance(shape, PatternShape):
            fields = (shape.opening, shape.pattern_ids)
        elif isinstance(shape, FlightShape):
            fields = (list(Flight).index(shape.flight),)
        else:
            fields = (
                shape.length is not None,
                shape.length or 0,
                shape.orientation,
                shape.pattern_ids,
                shape.pattern_names,
            )
        return (self.kind.value, self.edition, *fields, self.restriction_ids, self.restriction_values)

    def search(self, slugs: Mapping[int, str], *, trapdoor_id: int | None) -> CategorySearch | None:
        """The listing filters of this category, or None when the listings cannot say it.

        `slugs` gives tag IDs their current slugs. The restriction `trapdoor_id` becomes the
        door type. Legacy extender types, unknown lengths, sizes such as `variable` and value
        limits have no listing filter. Neither has "no pattern", which only builds kept out
        of records lack, besides flying machines.
        """
        shape = self.shape
        tag_ids = (*shape.pattern_ids, *self.restriction_ids)
        if (
            self.restriction_values
            or not (shape.pattern_ids or isinstance(shape, FlightShape))
            or any(tag_id not in slugs for tag_id in tag_ids)
        ):
            return None
        search = CategorySearch(
            BuildKind.EXTENDER,
            self.edition,
            pattern_slug=tuple(slugs[tag_id] for tag_id in shape.pattern_ids),
            restriction_slug=tuple(slugs[tag_id] for tag_id in self.restriction_ids if tag_id != trapdoor_id),
        )
        if isinstance(shape, FlightShape):
            return replace(search, category=BuildKind.FLYING_MACHINE, flight=shape.flight)
        if isinstance(shape, DoorShape):
            if shape.opening is None or shape.orientation not in STORED_DOOR_ORIENTATIONS:
                return None
            door_type = (
                "Trapdoor" if trapdoor_id in self.restriction_ids else cast(StoredDoorOrientation, shape.orientation)
            )
            # The depth keeps 3x3 apart from 3x3x2, which is another category.
            opening = "x".join(map(str, shape.opening))
            return replace(search, category=BuildKind.DOOR, opening=opening, door_orientation=door_type)
        if isinstance(shape, PatternShape):
            if shape.opening:
                return replace(search, category=BuildKind.ENTRANCE, opening="x".join(map(str, shape.opening)))
            return replace(search, category=BuildKind.UTILITY)
        if shape.pattern_names or shape.length is None or shape.orientation not in EXTENDER_DIRECTIONS:
            return None
        direction = cast(ExtenderDirectionLiteral, shape.orientation)
        return replace(search, extender_direction=direction, length=shape.length)

    def without_restrictions(self) -> Self:
        return replace(self, restriction_ids=(), restriction_values=())

    def is_broader_than(self, other: Self) -> bool:
        """Whether this category has every build of `other` because it asks for strictly less.

        It has the same shape and a subset of `other`'s restrictions, each limit equal or looser.
        """
        if self == other or self.edition != other.edition or self.shape != other.shape:
            return False
        if not set(self.restriction_ids) <= set(other.restriction_ids):
            return False
        limits = {tag_id: (operator, value) for tag_id, operator, value in other.restriction_values}
        for tag_id, operator, value in self.restriction_values:
            if (theirs := limits.get(tag_id)) is None or theirs[0] != operator:
                return False
            if operator == "at_most" and Decimal(value) < Decimal(theirs[1]):
                return False
            if operator == "at_least" and Decimal(value) > Decimal(theirs[1]):
                return False
            if operator not in ("at_most", "at_least") and value != theirs[1]:
                return False
        return True

    def display_name(self, name: CatalogueName) -> CatalogueName:
        baseline = display_baseline.get()
        if baseline is not None:
            return baseline.render(name, kind=self.kind, ids=self.restriction_ids, record_category=True)
        return name


type ScopedCategory = tuple[int | None, CategoryIdentity]
"""A category within one version scope; a null version means all versions."""
