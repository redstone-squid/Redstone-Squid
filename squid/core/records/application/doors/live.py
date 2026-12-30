"""Read-only comparisons at a concrete opening size.

Families contribute separate variant configurations. Resolver IDs are local to a
lookup so alternatives cannot overwrite each other or combine their metrics.
The public result maps those IDs back to builds and retains variant evidence.
"""

import hashlib
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator
from pydantic_core import PydanticCustomError

from squid.core.builds.domain import STORED_DOOR_ORIENTATIONS, StoredDoorOrientation
from squid.core.builds.domain.expansion_evaluation import (
    PointStatus,
)
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.restrictions import matching_restrictions
from squid.core.records.domain import (
    RecordCriterion,
    RecordVersionShortcut,
)
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.credit import BuildCredit
from squid.core.records.domain.door_comparison import DoorComparison, EnteredConfiguration
from squid.core.records.domain.frontier import resolve_frontier
from squid.core.records.domain.models import DOOR_TIMING_METHODS
from squid.core.records.domain.ranking import resolve_record
from squid.core.versions.domain import Edition

_INVALID_VALUE = "invalid_value"

type LookupDimension = Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]
type LookupTagId = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
type LookupThreshold = tuple[
    LookupTagId, Literal["exact", "at_most", "at_least"], Annotated[str, Field(max_length=128)]
]


class DoorRecordCategory(BaseModel):
    """A record category; no version means all approved versions.

    Pattern IDs match the complete pattern set; restriction IDs select a subset.
    Parameterized restrictions also require (tag ID, operator, value) thresholds.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    edition: Edition = "Java"
    orientation: StoredDoorOrientation = "Door"
    pattern_ids: Annotated[frozenset[LookupTagId], Field(max_length=64)] = frozenset()
    restriction_ids: Annotated[frozenset[LookupTagId], Field(max_length=64)] = frozenset()
    restriction_values: Annotated[tuple[LookupThreshold, ...], Field(max_length=64)] = ()
    version_id: Annotated[int, Field(strict=True, ge=1, le=2**15 - 1)] | None = None

    @model_validator(mode="after")
    def validate_thresholds(self) -> Self:
        ids = [tag_id for tag_id, _, _ in self.restriction_values]
        if len(ids) != len(set(ids)) or not set(ids) <= self.restriction_ids:
            msg = "Threshold IDs must be unique and included in restriction_ids."
            raise ValueError(msg)
        return self

    def matching_sources(self, sources: Sequence[CandidateBuild], version_id: int | None) -> tuple[CandidateBuild, ...]:
        """Select edition-specific entrants before evaluating their opening domains."""
        values = {tag: (operator, value) for tag, operator, value in self.restriction_values}
        matches: list[CandidateBuild] = []
        for source in sources:
            if self.edition not in source.editions or (version_id is not None and version_id not in source.version_ids):
                continue
            source = source.for_edition(self.edition)
            if source.door is None or source.door.orientation != self.orientation:
                continue
            if frozenset(tag.id for tag in source.types) != self.pattern_ids:
                continue
            if (
                matching_restrictions({tag.id: tag for tag in source.restrictions}, self.restriction_ids, values)
                is not None
            ):
                matches.append(source)
        return tuple(matches)

    def identity_for_opening(self, opening: tuple[int, int, int]) -> CategoryIdentity:
        return CategoryIdentity(
            DoorShape.at_opening(opening, self.orientation, tuple(sorted(self.pattern_ids))),
            tuple(sorted(self.restriction_ids)),
            tuple(sorted(self.restriction_values)),
            self.edition,
        )


class DoorRecordQuery(DoorRecordCategory):
    """Door record filters, version scope and criterion shared across opening sizes."""

    # These identities also come from approved builds. Persisted pattern sets and
    # text-valued tags can exceed the legacy width-range form's input limits.
    pattern_ids: frozenset[LookupTagId] = frozenset()
    restriction_values: Annotated[
        tuple[tuple[LookupTagId, Literal["exact", "at_most", "at_least"], str], ...], Field(max_length=64)
    ] = ()
    scope: RecordVersionShortcut = RecordVersionShortcut.ALL_TIME
    criterion: RecordCriterion = RecordCriterion.SMALLEST

    @model_validator(mode="after")
    def scoped_version(self) -> Self:
        if self.version_id is not None:
            msg = "A regional record follows its version scope. Set the version on the snapshot."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        return self

    @classmethod
    def comparing(cls, identity: CategoryIdentity, version_id: int | None) -> Self | None:
        """The query that compares a door category's smallest builds at every opening size.

        A versioned category maps to the up-to-date scope; callers check that the
        publication's version matches. Returns None for extenders.
        """
        shape = identity.shape
        if not isinstance(shape, DoorShape) or shape.orientation not in STORED_DOOR_ORIENTATIONS:
            return None
        return cls.model_validate(
            {
                "edition": identity.edition,
                "orientation": shape.orientation,
                "pattern_ids": frozenset(shape.pattern_ids),
                "restriction_ids": frozenset(identity.restriction_ids),
                "restriction_values": identity.restriction_values,
                "scope": RecordVersionShortcut.ALL_TIME if version_id is None else RecordVersionShortcut.UP_TO_DATE,
            }
        )

    @property
    def key(self) -> str:
        # Point lookups use this same publication regardless of which opening they read.
        value = self.model_dump(mode="json", include=set(DoorRecordQuery.model_fields))
        for field in ("pattern_ids", "restriction_ids", "restriction_values"):
            value[field] = sorted(value[field])
        # Stored keys, and the multi-size record IDs that hang off them, were hashed under this name.
        value["type_ids"] = value.pop("pattern_ids")
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _validate_opening(value: object) -> object:
    # The HTTP adapter permits coercion even for strict Pydantic fields.
    if isinstance(value, (list, tuple)) and any(type(axis) is not int for axis in value):
        msg = "Opening coordinates must be integers."
        raise ValueError(msg)
    return value


DoorOpeningCoordinates = Annotated[
    tuple[LookupDimension, LookupDimension, LookupDimension], BeforeValidator(_validate_opening)
]


class DoorRecordLookup(DoorRecordCategory):
    """A concrete opening and title in a record category."""

    opening: DoorOpeningCoordinates
    criterion: RecordCriterion = RecordCriterion.SMALLEST

    @property
    def identity(self) -> CategoryIdentity:
        return self.identity_for_opening(self.opening)


def evaluate_door_record(
    request: DoorRecordLookup, sources: Sequence[CandidateBuild], *, evaluated_at: datetime
) -> DoorComparison:
    """Compare sources already filtered to the requested tags and version."""
    configurations: list[EnteredConfiguration] = []
    for source in sorted(sources, key=lambda source: source.candidate.build_id):
        configurations.extend(source.configurations_at(request.opening, first_id=len(configurations)))
    return resolve_door_configurations(request, tuple(configurations), evaluated_at=evaluated_at)


def resolve_door_configurations(
    request: DoorRecordLookup,
    configurations: tuple[EnteredConfiguration, ...],
    *,
    evaluated_at: datetime,
) -> DoorComparison:
    """Compare configurations with proven membership; IDs must index the tuple.

    Uncertain expansion claims stay in the evidence but cannot compete until
    membership at this opening is established.
    """
    eligible = tuple(
        configuration.as_candidate()
        for configuration in configurations
        if configuration.membership is PointStatus.SUPPORTED
    )
    methods = tuple(method.value for method in DOOR_TIMING_METHODS)
    frontier = resolve_frontier(eligible, methods) if request.criterion is RecordCriterion.FRONTIER else None
    result = frontier.as_record() if frontier is not None else resolve_record(request.criterion, eligible, methods)

    credit = BuildCredit(eligible)
    build_result = credit.record(result) if frontier is None else credit.frontier(frontier).as_record()
    return DoorComparison(
        request.opening,
        request.criterion,
        request.version_id,
        evaluated_at,
        build_result,
        result.holder_ids,
        tuple(configurations),
        frontier,
    )
