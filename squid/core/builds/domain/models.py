"""Build value types and shared behavior. Persisted entities live in squid.core.builds.models."""

import re
import uuid
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, fields
from enum import Enum, IntEnum, StrEnum, auto
from fractions import Fraction
from typing import (
    Any,
    Literal,
    NotRequired,
    Self,
    TypedDict,
    cast,
    get_args,
    overload,
    override,
)

from squid.core.builds.domain.door_openings import DoorMatch
from squid.core.builds.domain.opening_filter import ANY_DOOR_OPENING, DoorOpeningFilter
from squid.core.errors import DataIntegrityError, InvalidStateError
from squid.core.filters import MatchMode, MeasurementBounds, SetMatchMode
from squid.core.schematics.domain.flight import Flight
from squid.core.versions.domain import Edition
from squid_i18n import md_tr


@dataclass(frozen=True, slots=True)
class PublicBuildPreview:
    """The preferred HTTPS image for a public build card; a video's is a still from it."""

    kind: Literal["render", "image", "video"]
    url: str
    width: int | None = None
    height: int | None = None
    thumbnail_url: str | None = None
    medium_url: str | None = None


RecordCategoryLiteral = Literal["Smallest", "Fastest", "First"]
RECORD_CATEGORIES: Sequence[RecordCategoryLiteral] = cast(
    Sequence[RecordCategoryLiteral], get_args(RecordCategoryLiteral)
)
StoredDoorOrientation = Literal["Door", "Skydoor"]
STORED_DOOR_ORIENTATIONS = cast(Sequence[StoredDoorOrientation], get_args(StoredDoorOrientation))
FLIPPABLE_ORIENTATIONS: tuple[StoredDoorOrientation, ...] = ("Skydoor",)
DoorOrientation = Literal["Door", "Skydoor", "Trapdoor"]
"""The kinds of door people pick between. A trapdoor is a skydoor with the Full Trapdoor restriction."""
DOOR_ORIENTATIONS = cast(Sequence[DoorOrientation], get_args(DoorOrientation))
"""Orientations whose openings read the same either way round, so 3x4 is also 4x3."""
ExtenderDirectionLiteral = Literal["Horizontal", "Upward", "Downward"]
EXTENDER_DIRECTIONS = cast(Sequence[ExtenderDirectionLiteral], get_args(ExtenderDirectionLiteral))
RestrictionTypeLiteral = Literal["wiring-placement", "animated", "component", "miscellaneous"]
RESTRICTIONS = cast(Sequence[RestrictionTypeLiteral], get_args(RestrictionTypeLiteral))
# `build_links.media_type` is plain text with no CHECK constraint, so widening this needs no
# schema change. `schematic` links point at the user-facing download of an uploaded file;
# `render` links point at a generated preview image and are always replaceable.
MediaTypeLiteral = Literal["image", "video", "world-download", "schematic", "render"]


class AttachmentKind(StrEnum):
    """Media a listing can require its builds to have, counting only what the public can see."""

    IMAGE = "image"
    """An uploaded or linked picture. Renders don't count, since every one comes from a schematic."""
    VIDEO = "video"
    SCHEMATIC = "schematic"
    """A linked schematic, or one shared for viewing or download."""


class SchematicDuplicateSource(TypedDict):
    """The submitted attachment which produced duplicate evidence."""

    attachment_id: str
    filename: str


class SchematicDuplicateInfo(TypedDict):
    """One machine-detected schematic resemblance retained for reviewers."""

    build_id: int
    title: NotRequired[str]
    tier: Literal["identical", "structural-match", "near"]
    footprint_distance: float
    source_attachments: NotRequired[list[SchematicDuplicateSource]]


type AttachmentFailureStage = Literal["classification", "download", "mirror", "analysis", "duplicate-check", "record"]


class AttachmentFailureInfo(TypedDict):
    """One submitted attachment that could not complete enrichment."""

    attachment_id: str
    filename: str
    stage: AttachmentFailureStage
    detail: str


class AttachmentResolution(TypedDict):
    issue: AttachmentFailureInfo
    reason: str
    added_url: str | None


class Info(TypedDict, total=False):
    """Build data kept until we have a proper way to process it.

    Facts the bot understands belong in columns, not here.
    """

    new_community_tags: list[Any]
    schematic_duplicates: list[SchematicDuplicateInfo]
    attachment_failures: list[AttachmentFailureInfo]
    attachment_resolutions: list[AttachmentResolution]
    inference_review_notes: list[str]
    source_submission: dict[str, Any]


class BuildStatus(IntEnum):
    """The review status of a build."""

    PENDING = 0
    APPROVED = 1
    REJECTED = 2


class PublicBuildStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    UNKNOWN = "unknown"

    @classmethod
    def from_status(cls, status: BuildStatus | None) -> Self:
        return cls[status.name] if status is not None else cls.UNKNOWN


class EditAccess(Enum):
    """How much of a build someone may edit."""

    NONE = auto()
    SHOWCASE_TAGS = auto()
    FULL = auto()

    @classmethod
    def of(cls, maintainers: AbstractSet[int], account_id: int | None, *, may_edit_any: bool) -> EditAccess:
        """Whether this account may open an editor for a build with these maintainers.

        The edit policy decides whether a maintainer's change can apply directly or needs review.
        """
        return cls.FULL if may_edit_any or account_id in maintainers else cls.NONE


class BuildKind(StrEnum):
    """What a build is. The rules define records for every kind but `OTHER`."""

    DOOR = "door"
    ENTRANCE = "entrance"
    EXTENDER = "extender"
    UTILITY = "utility"
    FLYING_MACHINE = "flying_machine"
    OTHER = "other"

    @override
    @classmethod
    def _missing_(cls, value: object) -> BuildKind | None:
        # Edit history, events and older submissions capitalise the kind.
        return cls._value2member_map_.get(value.lower()) if isinstance(value, str) else None  # type: ignore


SCHEMATIC_REQUIRED = frozenset({BuildKind.FLYING_MACHINE})
"""Kinds of build that must have a schematic, which then decides their component tags."""


@dataclass(frozen=True, slots=True)
class BuildListFilters:
    categories: tuple[BuildKind, ...] = ()
    version_ids: tuple[int, ...] = ()
    version: str | None = None
    """A compatible release's number, such as 1.21.5, in `edition` when that is set."""
    tag_ids: tuple[int, ...] = ()
    tag_slugs: tuple[str, ...] = ()
    """Current or former slugs."""
    public_account_ids: tuple[uuid.UUID, ...] = ()
    """A publicly attributed account in any credit role, on the same credit as `creator_name_ids` when both are set."""
    creator_name_ids: tuple[int, ...] = ()
    unattributed: bool = False
    """Match only credits under `creator_name_ids` that no public account owns."""
    door_opening: DoorOpeningFilter = ANY_DOOR_OPENING
    door_families: tuple[DoorMatch, ...] | None = None
    """The expandable and tileable doors `door_opening` keeps. The repository fills this in; callers leave it None."""

    account_match: MatchMode = MatchMode.ANY
    creator_match: SetMatchMode = SetMatchMode.ANY
    version_match: MatchMode = MatchMode.ANY
    tag_match: MatchMode = MatchMode.ALL
    edition: Edition | None = None
    door_orientations: tuple[DoorOrientation, ...] = ()
    extender_directions: tuple[ExtenderDirectionLiteral, ...] = ()
    flight: Flight | None = None
    """What a flying machine must be able to do, using only its movements that fit `measurements`."""
    pattern_slugs: tuple[str, ...] = ()
    pattern_match: SetMatchMode = SetMatchMode.ANY
    restriction_slugs: tuple[str, ...] = ()
    restriction_match: SetMatchMode = SetMatchMode.ALL
    """ANY and ALL accept stronger tiers of a chosen restriction. EXACT with no slugs keeps unrestricted builds."""
    measurements: MeasurementBounds = ()
    attachments: tuple[AttachmentKind, ...] = ()
    """Media the build must have, all of it."""
    query: str = ""
    lenient_query: bool = False
    """Read a `query` the search grammar rejects as plain words instead of failing."""


EMPTY_BUILD_FILTERS = BuildListFilters()


class FrozenField[T]:
    """A descriptor that makes an attribute immutable after it has been set."""

    __slots__ = ("_private_name",)

    def __init__(self, name: str) -> None:
        self._private_name = "__frozen_" + name

    @overload
    def __get__(self, instance: None, owner: type[object]) -> Self: ...

    @overload
    def __get__(self, instance: object, owner: type[object]) -> T: ...

    def __get__(self, instance: object | None, owner: type[object] | None = None) -> T | Self:
        if instance is None:
            return self
        return getattr(instance, self._private_name)

    def __set__(self, instance: object, value: T) -> None:
        if hasattr(instance, self._private_name):
            name = self._private_name[1:]
            raise InvalidStateError(md_tr(t"builds-attribute-immutable = Attribute `{name}` is immutable!")) from None

        setattr(instance, self._private_name, value)


def frozen_field(**kwargs: Any) -> Any:
    """A field that is immutable after it has been set. See `dataclasses.field` for more information."""
    metadata = kwargs.pop("metadata", {}) | {"frozen": True}
    return field(**kwargs, metadata=metadata)


def freeze_fields[T](cls: type[T]) -> type[T]:
    """Replace dataclass fields marked with frozen metadata by write-once descriptors.

    The presence of the metadata key is enough; its value is not checked.
    Already-frozen dataclasses are returned unchanged.

    Raises:
        InvalidStateError: If cls is not a dataclass.
    """

    cls_fields = getattr(cls, "__dataclass_fields__", None)
    if cls_fields is None:
        class_name = cls.__name__
        raise InvalidStateError(md_tr(t"builds-not-dataclass = {class_name} is not a dataclass"))

    params = cls.__dataclass_params__  # type: ignore
    if params.frozen:
        return cls

    for f in fields(cls):  # type: ignore
        if "frozen" in f.metadata:
            setattr(cls, f.name, FrozenField(f.name))
    return cls


def sort_restrictions(
    restrictions: Sequence[str],
    definitions: Mapping[str, RestrictionTypeLiteral | None],
) -> dict[RestrictionTypeLiteral, list[str]]:
    """Group known names by restriction type using their canonical spelling.

    Matching ignores case. Unknown names are omitted; duplicates are retained
    in input order within each group.

    Raises:
        DataIntegrityError: If a known restriction has no recorded type.
    """
    definitions_by_name: dict[str, tuple[str, RestrictionTypeLiteral | None]] = {
        name.lower(): (name, restriction_type) for name, restriction_type in definitions.items()
    }
    buckets: dict[RestrictionTypeLiteral, list[str]] = {
        "wiring-placement": [],
        "animated": [],
        "component": [],
        "miscellaneous": [],
    }
    for restriction in restrictions:
        definition = definitions_by_name.get(restriction.lower())
        if definition is None:
            continue
        canonical_name, restriction_type = definition
        if restriction_type is None:
            msg = "The type is supposed to never be None, this is a bug in the database."
            raise DataIntegrityError(msg, context={"restriction": canonical_name})
        buckets[restriction_type].append(canonical_name)
    return buckets


_TIME_PATTERN = re.compile(r"[~≈]?\s*(?P<value>[+-]?(?:\d+(?:\.\d+)?|\.\d+))(?:\s*-?\s*(?P<unit>[a-z][a-z\s_-]*))?")
"""A number with an optional approximation marker and an optional unit."""

_COMPOUND_TIME_TERM = re.compile(
    r"(?P<value>\d+(?:\.\d+)?|\.\d+)\s*(?P<unit>hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)(?![a-z])"
)

_TICKS_PER_UNIT: Mapping[str, int] = {
    # A bare number is seconds, which is how submissions and the inference prompt quote timings.
    "": 20,
    "s": 20,
    "sec": 20,
    "secs": 20,
    "second": 20,
    "seconds": 20,
    "m": 1200,
    "min": 1200,
    "mins": 1200,
    "minute": 1200,
    "minutes": 1200,
    "h": 72000,
    "hr": 72000,
    "hrs": 72000,
    "hour": 72000,
    "hours": 72000,
    "t": 1,
    "gt": 1,
    "tick": 1,
    "ticks": 1,
    "gametick": 1,
    "gameticks": 1,
    "rt": 2,
    "redstonetick": 2,
    "redstoneticks": 2,
}


def _parse_compound_time(value: str) -> Fraction | None:
    """Read descending hour/minute/second terms without combining separate measurements."""
    remaining = value.removeprefix("~").removeprefix("≈").strip()
    previous_unit = float("inf")
    total = Fraction(0)
    terms = 0
    while remaining:
        match = _COMPOUND_TIME_TERM.match(remaining)
        if match is None:
            return None
        unit = _TICKS_PER_UNIT[match["unit"]]
        if unit >= previous_unit:
            return None
        total += Fraction(match["value"]) * unit
        previous_unit = unit
        terms += 1
        remaining = remaining[match.end() :].strip()
        if remaining.startswith("and "):
            remaining = remaining[4:].strip()
            if not remaining:
                return None
    return total if terms > 1 else None


def parse_time_string(time_string: str | None, *, exact: bool = False) -> int | None:
    """Convert a time string to game ticks, or return None for unrecognized input.

    A bare number means seconds; one minute is 1200 game ticks, one second is 20, and one redstone
    tick is two game ticks. For example, "1.5s" gives 30 and "3 redstone ticks"
    gives 6. Compound durations such as "4h 47m 30s" are also accepted.
    Approximation markers such as "~" are ignored. Fractional ticks
    use Python's round(), which rounds exact halves to the nearest even integer.
    With exact=True, fractional ticks return None.
    """
    if time_string is None:
        return None

    value = time_string.strip().lower()
    match = _TIME_PATTERN.fullmatch(value)
    try:
        if match is None:
            ticks = _parse_compound_time(value)
        else:
            # Separators inside a unit are noise, so "game ticks" and "game-ticks" both mean "gameticks".
            unit = re.sub(r"[\s_-]+", "", match["unit"] or "")
            ticks_per_unit = _TICKS_PER_UNIT.get(unit)
            if ticks_per_unit is None:
                return None
            ticks = Fraction(match["value"]) * ticks_per_unit
    except ValueError:
        # Decimal inputs can exceed Python's integer conversion limit.
        return None
    if ticks is None or (exact and ticks.denominator != 1):
        return None
    return round(ticks)
