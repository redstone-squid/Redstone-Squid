"""Record category identities and their stored keys."""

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

    Callers provide sorted restriction IDs and values; `key` preserves their order.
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

    def without_restrictions(self) -> Self:
        return replace(self, restriction_ids=(), restriction_values=())

    def display_name(self, name: CatalogueName, criterion: str) -> CatalogueName:
        baseline = display_baseline.get()
        if baseline is not None and baseline.applies(self.kind):
            return baseline.display(name, present=baseline.id in self.restriction_ids, criterion=criterion)
        return name

    @property
    def key(self) -> str:
        restriction_key = ",".join(str(tag_id) for tag_id in self.restriction_ids)
        value_key = ",".join(f"{tag_id}:{operator}:{value}" for tag_id, operator, value in self.restriction_values)
        suffix = ":bedrock" if self.edition == "Bedrock" else ""
        shape = self.shape
        types = ",".join(map(str, shape.type_ids))
        if isinstance(shape, DoorShape):
            fields = f"door|{shape.size}|t[{types}]|{shape.orientation}"
        else:
            fields = f"extender|{shape.orientation}|{shape.length}|t[{types or ','.join(shape.type_names)}]"
        return f"{self.kind.value}:{fields}:r[{restriction_key}]:p[{value_key}]{suffix}"

    @staticmethod
    def edition_from_key(key: str) -> Edition:
        return "Bedrock" if key.endswith(":bedrock") else "Java"

    @classmethod
    def from_key(cls, key: str) -> Self | None:
        """Parse a stored category key, returning `None` for unrecognized syntax.

        This checks the serialized structure, not whether the referenced tags exist
        or their operators and values form a valid category.
        """
        try:
            edition = cls.edition_from_key(key)
            kind_value, remainder = key.removesuffix(":bedrock").split(":", maxsplit=1)
            shape_fields, restriction_part = remainder.rsplit(":r[", maxsplit=1)
            raw_ids, separator, raw_values = restriction_part.partition("]:p[")
            if not separator or not raw_values.endswith("]"):
                return None
            restriction_ids = tuple(int(value) for value in raw_ids.split(",") if value)
            values = tuple(
                (int(tag_id), operator, value)
                for item in raw_values.removesuffix("]").split(",")
                if item
                for tag_id, operator, value in (item.split(":", maxsplit=2),)
            )
            kind, first, second, third = shape_fields.split("|")
            if kind != kind_value:
                return None
            raw_types = second if kind == "door" else third
            if not raw_types.startswith("t[") or not raw_types.endswith("]"):
                return None
            types = tuple(raw_types[2:-1].split(",")) if raw_types[2:-1] else ()
            shape: DoorShape | ExtenderShape
            if kind == "door":
                shape = DoorShape(first, third, tuple(map(int, types)))
            elif kind == "extender":
                length = None if second == "None" else int(second)
                if all(value.isdecimal() for value in types):
                    shape = ExtenderShape(length, first, tuple(map(int, types)))
                else:
                    shape = ExtenderShape(length, first, type_names=types)
            else:
                return None
            return cls(shape, restriction_ids, values, edition)
        except ValueError:
            return None
