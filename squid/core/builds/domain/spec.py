"""A build's editable fields, independent of how they are stored or entered.

Inference, prefill, recalculation and submission all describe a build before it exists, or
before it is saved. `BuildSpec` is that description, in the stored model's vocabulary and
encodings. `Build.from_spec` turns a spec into an unsaved model.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from types import NoneType
from typing import Annotated, Self

from pydantic import Discriminator, Tag, TypeAdapter

from squid.core.builds.domain.credits import Credit
from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.domain.models import BuildCategory, DoorOrientationLiteral, MediaTypeLiteral
from squid.core.builds.domain.tags import RestrictionField, UnresolvedTags
from squid.core.builds.errors import InvalidBuildError
from squid.core.errors import JSONValue

type Dimensions = tuple[int | None, int | None, int | None]
"""Width, height, and depth in blocks; None leaves an individual dimension unknown."""

UNKNOWN_DIMENSIONS: Dimensions = (None, None, None)


@dataclass(frozen=True, slots=True)
class MediaLink:
    """An external media URL attached to a build."""

    url: str
    media_type: MediaTypeLiteral


@dataclass(frozen=True, slots=True, kw_only=True)
class DoorSpec:
    """A door's opening, orientation, timings in game ticks, and expansion document."""

    orientation: DoorOrientationLiteral | None = None
    parameterization: DoorParameterization | None = None
    door_dimensions: Dimensions = UNKNOWN_DIMENSIONS
    normal_opening_time: int | None = None
    normal_closing_time: int | None = None
    visible_opening_time: int | None = None
    visible_closing_time: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ExtenderSpec:
    """An extender's movement, with timings in game ticks."""

    orientation: str | None = None
    extension_length: int | None = None
    extender_type: str | None = None
    extension_time: int | None = None
    retraction_time: int | None = None


def _category_tag(value: object) -> str:
    # Stored details carry no kind, but only an extender has an extension length.
    if isinstance(value, ExtenderSpec) or (isinstance(value, dict) and "extension_length" in value):
        return "extender"
    return "door"


type CategorySpec = Annotated[
    Annotated[DoorSpec, Tag("door")] | Annotated[ExtenderSpec, Tag("extender")], Discriminator(_category_tag)
]


@dataclass(frozen=True, slots=True, kw_only=True)
class BuildSpec:
    """What is known about one build, before or apart from its stored row.

    `None` and empty tuples mean unknown. `category` is `None` while nobody has decided what
    kind of build it is; `details` can then hold door or extender details that were found
    anyway. Once a category is set, `details` is that category's spec, or `None` for a
    category without any.

    Restriction and pattern lists hold display names. Names that matched no approved tag are
    kept in `unresolved` so they are not lost.
    """

    category: BuildCategory | None = None
    display_name: str | None = None
    description: str | None = None
    dimensions: Dimensions = UNKNOWN_DIMENSIONS
    version_spec: str | None = None
    versions: tuple[str, ...] = ()
    patterns: tuple[str, ...] = ()
    wiring_placement_restrictions: tuple[str, ...] = ()
    animated_restrictions: tuple[str, ...] = ()
    component_restrictions: tuple[str, ...] = ()
    miscellaneous_restrictions: tuple[str, ...] = ()
    unresolved: UnresolvedTags = field(default_factory=UnresolvedTags)
    credits: tuple[Credit, ...] = ()
    links: tuple[MediaLink, ...] = ()
    completion_time: str | None = None
    details: CategorySpec | None = None

    def __post_init__(self) -> None:
        if self.category is not None and not isinstance(self.details, _details_type(self.category) or NoneType):
            msg = "The build spec does not match the selected category."
            raise InvalidBuildError(msg, context={"category": self.category})

    def with_category(self, category: BuildCategory | None) -> Self:
        """Choose a category, keeping common fields and details that still apply.

        Switching to a category with details starts them empty. An undecided category keeps
        whatever details were found.
        """
        details = _details_type(category)
        if category is None or isinstance(self.details, details or NoneType):
            return replace(self, category=category)
        return replace(self, category=category, details=details() if details is not None else None)

    @property
    def door(self) -> DoorSpec | None:
        return self.details if isinstance(self.details, DoorSpec) else None

    @property
    def extender(self) -> ExtenderSpec | None:
        return self.details if isinstance(self.details, ExtenderSpec) else None

    @classmethod
    def from_json(cls, value: object) -> Self:
        """Decode a spec stored by `to_json`."""
        return _JSON.validate_python(value)  # type: ignore[return-value]

    def to_json(self) -> dict[str, JSONValue]:
        return _JSON.dump_python(self, mode="json")

    @property
    def restrictions(self) -> Mapping[RestrictionField, Sequence[str]]:
        """Restriction names by the field that holds them."""
        return {
            "wiring_placement_restrictions": self.wiring_placement_restrictions,
            "animated_restrictions": self.animated_restrictions,
            "component_restrictions": self.component_restrictions,
            "miscellaneous_restrictions": self.miscellaneous_restrictions,
        }


def _details_type(category: BuildCategory | None) -> type[DoorSpec] | type[ExtenderSpec] | None:
    match category:
        case BuildCategory.DOOR:
            return DoorSpec
        case BuildCategory.EXTENDER:
            return ExtenderSpec
        case _:
            return None


_JSON = TypeAdapter(BuildSpec)
