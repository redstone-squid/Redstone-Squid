"""Record category identities."""

from dataclasses import dataclass, replace
from typing import Self

from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.records.domain.models import BuildKind
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class DoorShape:
    size: str
    orientation: str
    type_ids: tuple[int, ...] = ()

    @classmethod
    def at_opening(cls, opening: tuple[int, int, int], orientation: str, type_ids: tuple[int, ...]) -> Self:
        width, height, depth = opening
        size = f"{width}x{height}" + (f"x{depth}" if depth != 1 else "")
        return cls(size, orientation, type_ids)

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
    type_ids: tuple[int, ...] = ()
    type_names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CategoryIdentity:
    """A stable category identity shared by qualifying builds.

    Callers provide sorted type IDs, restriction IDs and values, so equal categories compare equal.
    Identities sort in an arbitrary but stable order, for deterministic batches.
    """

    shape: DoorShape | ExtenderShape
    restriction_ids: tuple[int, ...] = ()
    restriction_values: tuple[tuple[int, str, str], ...] = ()
    edition: Edition = "Java"

    @property
    def kind(self) -> BuildKind:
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
            fields: tuple[object, ...] = (shape.size, shape.orientation, shape.type_ids)
        else:
            fields = (shape.length is not None, shape.length or 0, shape.orientation, shape.type_ids, shape.type_names)
        return (self.kind.value, self.edition, *fields, self.restriction_ids, self.restriction_values)

    def without_restrictions(self) -> Self:
        return replace(self, restriction_ids=(), restriction_values=())

    def display_name(self, name: CatalogueName, criterion: str) -> CatalogueName:
        baseline = display_baseline.get()
        if baseline is not None:
            return baseline.render(
                name, kind=self.kind, ids=self.restriction_ids, record_category=True, criterion=criterion
            )
        return name


type ScopedCategory = tuple[int | None, CategoryIdentity]
"""A category within one version scope; a null version means all versions."""
