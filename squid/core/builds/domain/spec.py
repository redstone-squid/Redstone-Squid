"""A build's editable fields, independent of how they are stored or entered.

Inference, prefill, recalculation, submission and editing all describe a build before it
exists, or before a change is saved. `BuildSpec` is that description, in the stored model's
vocabulary and encodings. `Build.from_spec` turns a spec into an unsaved model, `Build.spec`
reads one back, and `Build.apply_spec` writes one onto a saved build.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields, is_dataclass, replace
from types import NoneType
from typing import Annotated, Self
from urllib.parse import urlsplit

from pydantic import Discriminator, Tag, TypeAdapter
from pydantic import ValidationError as PydanticValidationError

from squid.core.builds.domain.credits import Credit
from squid.core.builds.domain.door_form import DoorFormKind
from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.measurements import (
    UNKNOWN_DIMENSIONS,
    BuildSize,
    Dimensions,
    DoorMeasurements,
    EntranceSpec,
)
from squid.core.builds.domain.models import BuildKind, DoorOrientation, MediaTypeLiteral
from squid.core.builds.domain.tags import RESTRICTION_FIELDS, RestrictionField, UnresolvedTags
from squid.core.builds.domain.timing import EXTENDER_TIMINGS, TimingConvention
from squid.core.builds.domain.version_spec import VersionSpec
from squid.core.builds.errors import InvalidBuildError
from squid.core.errors import JSONValue, ValidationError
from squid.core.schematics.domain.flight import MovementMode
from squid.core.tags.domain.official import Trait
from squid.core.tags.official import OFFICIAL_TAGS

MAX_REPORTED_VOLUME = (1 << 53) - 1
"""Largest whole volume all form clients can represent exactly."""


@dataclass(frozen=True, slots=True)
class MediaLink:
    """An external media URL attached to a build."""

    url: str
    media_type: MediaTypeLiteral

    @staticmethod
    def is_web_url(value: str) -> bool:
        """Whether `value` is an absolute HTTP(S) URL without whitespace, control characters or malformed host syntax."""
        if any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in value):
            return False
        try:
            parsed = urlsplit(value)
            return parsed.scheme in {"http", "https"} and bool(parsed.hostname)
        except ValueError:
            return False

    @classmethod
    def guess(cls, url: str) -> Self:
        """Link `url` as the media its host or file extension suggests, a world download otherwise."""
        parts = urlsplit(url)
        host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
        path = parts.path.casefold()
        if host in _VIDEO_HOSTS or path.endswith(_VIDEO_EXTENSIONS):
            return cls(url, "video")
        if host in _IMAGE_HOSTS or path.endswith(_IMAGE_EXTENSIONS):
            return cls(url, "image")
        return cls(url, "world-download")

    @classmethod
    def read_list(cls, value: JSONValue) -> tuple[Self, ...]:
        """Read links answered as `[{"url": ..., "kind": ...}]`, the form's `link_list` values.

        Raises:
            ValidationError: `value` is not such a list, a URL is not an absolute web URL, or a kind
                is not one of `LINK_KINDS`.
        """
        if not isinstance(value, list):
            msg = "Links must be a list."
            raise ValidationError(msg)
        links: list[Self] = []
        for item in value:
            url = item.get("url") if isinstance(item, dict) else None
            kind = item.get("kind") if isinstance(item, dict) else None
            if not isinstance(url, str) or not cls.is_web_url(url) or kind not in LINK_KINDS:
                msg = "Each link needs a web URL and a known kind."
                raise ValidationError(msg)
            links.append(cls(url, kind))
        return tuple(links)

    def to_json(self) -> dict[str, JSONValue]:
        return {"url": self.url, "kind": self.media_type}


LINK_KINDS: tuple[MediaTypeLiteral, ...] = ("image", "video", "world-download")
"""The kinds of link a submitter can attach; schematics and renders come from uploads."""
_VIDEO_HOSTS = frozenset({"youtube.com", "youtu.be", "vimeo.com", "bilibili.com", "b23.tv", "streamable.com"})
_IMAGE_HOSTS = frozenset({"imgur.com", "i.imgur.com", "gyazo.com", "i.gyazo.com"})
_VIDEO_EXTENSIONS = (".mp4", ".webm", ".mov", ".mkv")
_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif")


@dataclass(frozen=True, slots=True, kw_only=True)
class DoorSpec(EntranceSpec):
    """A door as its submitter describes it.

    The opening and timings are those of the door they built, which is only an example when the
    door is expandable or tileable. `BuildSpec.door_kind` says which it is.

    `Trapdoor` is accepted as an orientation; `BuildSpec` turns it into a skydoor with the restriction.
    """

    orientation: DoorOrientation = "Door"
    parameterization: ExpansionFormulas | None = None
    """How an expandable door expands."""
    tile: DoorMeasurements | None = None
    """One tile of a tileable door."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ExtenderSpec:
    """An extender's movement, with timings in game ticks."""

    orientation: str | None = None
    extension_length: int | None = None
    extender_type: str | None = None
    extension_time: int | None = None
    retraction_time: int | None = None
    extension_reset_time: int | None = None
    retraction_reset_time: int | None = None
    extension_time_approximate: bool = False
    retraction_time_approximate: bool = False
    extension_reset_time_approximate: bool = False
    retraction_reset_time_approximate: bool = False

    def __post_init__(self) -> None:
        for name in EXTENDER_TIMINGS:
            if getattr(self, name) is None:
                object.__setattr__(self, f"{name}_approximate", False)


@dataclass(frozen=True, slots=True, kw_only=True)
class FlyingMachineSpec:
    """The movements a flying machine can repeat, fastest first."""

    modes: tuple[MovementMode, ...] = ()

    def __post_init__(self) -> None:
        if len({(mode.displacement, mode.cycle_time) for mode in self.modes}) < len(self.modes):
            msg = "Two movements of a flying machine have the same displacement and cycle."
            raise ValueError(msg)
        ordered = sorted(self.modes, key=lambda mode: (-mode.speed, mode.cycle_time, mode.displacement))
        object.__setattr__(self, "modes", tuple(ordered))

    @classmethod
    def from_answer(cls, value: JSONValue) -> FlyingMachineSpec:
        """Read the form's `movement_mode_list` value.

        Raises:
            ValidationError: `value` is not a list of movements, or two are the same.
        """
        try:
            return _FLYING_MACHINE.validate_python({"modes": value})
        except PydanticValidationError as error:
            raise ValidationError(str(error)) from error

    def to_answer(self) -> JSONValue:
        """Write the value `from_answer` reads, with a cycle too long for a JavaScript number as text."""
        modes = _FLYING_MACHINE.dump_python(self, mode="json")["modes"]
        for mode in modes:
            if mode["cycle_time"] >= 1 << 53:
                mode["cycle_time"] = str(mode["cycle_time"])
        return modes


_FLYING_MACHINE = TypeAdapter(FlyingMachineSpec)


def _category_tag(value: object) -> str:
    # Stored details carry no kind, but only an extender has an extension length, only a flying
    # machine has modes, and only a door has an orientation among the entrance fields.
    keys = {field.name for field in fields(value)} if is_dataclass(value) else value
    if not isinstance(keys, set | dict):
        return "door"
    if "extension_length" in keys:
        return "extender"
    if "modes" in keys:
        return "flying_machine"
    return "door" if "orientation" in keys else "entrance"


type CategorySpec = Annotated[
    Annotated[DoorSpec, Tag("door")]
    | Annotated[EntranceSpec, Tag("entrance")]
    | Annotated[ExtenderSpec, Tag("extender")]
    | Annotated[FlyingMachineSpec, Tag("flying_machine")],
    Discriminator(_category_tag),
]


@dataclass(frozen=True, slots=True, kw_only=True)
class BuildSpec:
    """What is known about one build, before or apart from its stored row.

    `None` and empty tuples mean unknown. `category` is `None` while nobody has decided what
    kind of build it is; `details` can then hold door or extender details that were found
    anyway. Once a category is set, `details` is that category's spec, filled in empty when
    omitted, or `None` for a category without any.

    Restriction and pattern lists hold display names. Names that matched no approved tag are
    kept in `unresolved` so they are not lost.
    """

    category: BuildKind | None = None
    display_name: str | None = None
    description: str | None = None
    dimensions: Dimensions = UNKNOWN_DIMENSIONS
    dimensions_approximate: bool = False
    reported_volume: int | None = None
    reported_volume_approximate: bool = False
    version_spec: VersionSpec | None = None
    unresolved_versions: str | None = None
    """The source's wording about releases, kept when `version_spec` could not hold all of it."""
    timing_convention: TimingConvention | None = None
    patterns: tuple[str, ...] = ()
    wiring_placement_restrictions: tuple[str, ...] = ()
    animated_restrictions: tuple[str, ...] = ()
    component_restrictions: tuple[str, ...] = ()
    miscellaneous_restrictions: tuple[str, ...] = ()
    unresolved: UnresolvedTags = field(default_factory=UnresolvedTags)
    credits: tuple[Credit, ...] = ()
    links: tuple[MediaLink, ...] = ()
    completion_time: str | None = None
    """A `CompletionDate`, or an older free-text note on when the build was finished."""
    completion_evidence: str | None = None
    """How anyone knows when the build was finished, such as the video it was first shown in."""
    predecessor_id: int | None = None
    """The published build this one is a later version of."""
    iteration_note: str | None = None
    """What changed since the earlier version, which a build with one must say."""
    server_address: str | None = None
    server_coordinates: str | None = None
    server_command: str | None = None
    details: CategorySpec | None = None

    def __post_init__(self) -> None:
        if self.reported_volume is None:
            object.__setattr__(self, "reported_volume_approximate", False)
        if self.dimensions == UNKNOWN_DIMENSIONS:
            object.__setattr__(self, "dimensions_approximate", False)
        if self.predecessor_id is None:
            object.__setattr__(self, "iteration_note", None)
        if isinstance(self.details, DoorSpec) and self.details.orientation == "Trapdoor":
            object.__setattr__(self, "details", replace(self.details, orientation="Skydoor"))
            if not self.has_trapdoor_restriction:
                names = (*self.wiring_placement_restrictions, OFFICIAL_TAGS.trapdoor.name)
                object.__setattr__(self, "wiring_placement_restrictions", names)
        if self.category is None:
            return
        expected = _details_type(self.category)
        if self.details is None and expected is not None:
            object.__setattr__(self, "details", expected())
        elif type(self.details) is not (expected or NoneType):
            msg = "The build spec does not match the selected category."
            raise InvalidBuildError(msg, context={"category": self.category})
        # The tags name the kind, and only that kind's facts apply.
        match self.door_kind:
            case DoorFormKind.TILEABLE if self.door and self.door.parameterization is not None:
                object.__setattr__(self, "details", replace(self.door, parameterization=None))
            case DoorFormKind.FIXED | DoorFormKind.EXPANDABLE if self.door and self.door.tile is not None:
                object.__setattr__(self, "details", replace(self.door, tile=None))
            case _:
                pass

    @property
    def door_kind(self) -> DoorFormKind | None:
        """Whether the door is one size, expandable or tileable; None for other builds."""
        if self.door is None:
            return None
        tags = (OFFICIAL_TAGS.named(name) for names in self.restrictions.values() for name in names)
        return DoorFormKind.of(
            (tag.key for tag in tags if tag is not None),
            has_formulas=self.door.parameterization is not None,
            has_tile=self.door.tile is not None,
        )

    @property
    def pictured_size(self) -> BuildSize:
        return BuildSize(
            dimensions=self.dimensions,
            dimensions_approximate=self.dimensions_approximate,
            reported_volume=self.reported_volume,
            reported_volume_approximate=self.reported_volume_approximate,
        )

    def with_category(self, category: BuildKind | None) -> Self:
        """Choose a category, keeping common fields and the details both categories share.

        A door and an entrance share their opening and timings. An undecided category keeps
        whatever details were found.
        """
        details = _details_type(category)
        if category is None or type(self.details) is (details or NoneType):
            return replace(self, category=category)
        if details is None:
            return replace(self, category=category, details=None)
        shared = {}
        if isinstance(self.details, EntranceSpec) and issubclass(details, EntranceSpec):
            shared = {field.name: getattr(self.details, field.name) for field in fields(EntranceSpec)}
        return replace(self, category=category, details=details(**shared))

    @property
    def has_trapdoor_restriction(self) -> bool:
        return any(_is_trapdoor(name) for names in self.restrictions.values() for name in names)

    @property
    def door_type(self) -> DoorOrientation | None:
        """What people call the door. A wall trapdoor is a `Door` that has the restriction."""
        if self.door is None:
            return None
        return (
            "Trapdoor"
            if self.door.orientation == "Skydoor" and self.has_trapdoor_restriction
            else self.door.orientation
        )

    def with_door_type(self, door_type: DoorOrientation) -> Self:
        """Set a door's orientation, and add or remove the trapdoor restriction to match."""
        assert self.door is not None
        kept = {
            field_name: tuple(name for name in getattr(self, field_name) if not _is_trapdoor(name))
            for field_name in RESTRICTION_FIELDS
        }
        return replace(self, details=replace(self.door, orientation=door_type), **kept)

    @property
    def entrance(self) -> EntranceSpec | None:
        """The opening and timings of an entrance or a door."""
        return self.details if isinstance(self.details, EntranceSpec) else None

    @property
    def door(self) -> DoorSpec | None:
        return self.details if isinstance(self.details, DoorSpec) else None

    @property
    def extender(self) -> ExtenderSpec | None:
        return self.details if isinstance(self.details, ExtenderSpec) else None

    @property
    def flying_machine(self) -> FlyingMachineSpec | None:
        return self.details if isinstance(self.details, FlyingMachineSpec) else None

    @classmethod
    def from_json(cls, value: object) -> Self:
        """Decode a spec stored by `to_json`."""
        if isinstance(value, dict) and "compatibility" in value:
            legacy = value.copy()
            declaration = legacy.pop("compatibility")
            legacy["unresolved_versions"] = legacy.pop("version_spec", None)
            legacy["version_spec"] = VersionSpec.from_legacy(declaration) if declaration else None
            value = legacy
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


def _is_trapdoor(name: str) -> bool:
    return (tag := OFFICIAL_TAGS.named(name)) is not None and tag.has(Trait.TRAPDOOR)


def _details_type(
    category: BuildKind | None,
) -> type[EntranceSpec] | type[ExtenderSpec] | type[FlyingMachineSpec] | None:
    match category:
        case BuildKind.DOOR:
            return DoorSpec
        case BuildKind.ENTRANCE:
            return EntranceSpec
        case BuildKind.EXTENDER:
            return ExtenderSpec
        case BuildKind.FLYING_MACHINE:
            return FlyingMachineSpec
        case _:
            return None


_JSON = TypeAdapter(BuildSpec)
