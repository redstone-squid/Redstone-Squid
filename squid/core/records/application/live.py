"""Read-only comparisons at a concrete opening size.

Families contribute separate branch configurations. Resolver IDs are local to a
lookup so alternatives cannot overwrite each other or combine their metrics.
The public result maps those IDs back to builds and retains branch evidence.
"""

import hashlib
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator
from pydantic_core import PydanticCustomError

from squid.core.builds.domain import DoorOrientationLiteral
from squid.core.builds.domain.expansion_evaluation import (
    ExpansionDiagnostic,
    NormalizedExpansion,
    PointStatus,
)
from squid.core.records.application.models import CandidateBuild
from squid.core.records.application.restrictions import matching_restrictions
from squid.core.records.domain import (
    RecordCriterion,
    VersionScope,
)
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.credit import BuildCredit
from squid.core.records.domain.door_evidence import LiveDoorConfiguration, LiveDoorRecord
from squid.core.records.domain.frontier import resolve_frontier
from squid.core.records.domain.models import DOOR_TIMING_METHODS
from squid.core.records.domain.resolution import resolve_record
from squid.core.versions.domain import Edition

_INVALID_VALUE = "invalid_value"

type LookupDimension = Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]
type LookupTagId = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
type LookupThreshold = tuple[
    LookupTagId, Literal["exact", "at_most", "at_least"], Annotated[str, Field(max_length=128)]
]


class DoorRecordCategory(BaseModel):
    """A record category; no version means all approved versions.

    Type IDs match the complete pattern set; restriction IDs select a subset.
    Parameterized restrictions also require (tag ID, operator, value) thresholds.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    edition: Edition = "Java"
    orientation: DoorOrientationLiteral = "Door"
    type_ids: Annotated[frozenset[LookupTagId], Field(max_length=64)] = frozenset()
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
            if frozenset(tag.id for tag in source.types) != self.type_ids:
                continue
            if (
                matching_restrictions({tag.id: tag for tag in source.restrictions}, self.restriction_ids, values)
                is not None
            ):
                matches.append(source)
        return tuple(matches)

    def identity_for_opening(self, opening: tuple[int, int, int]) -> CategoryIdentity:
        return CategoryIdentity(
            DoorShape.at_opening(opening, self.orientation, tuple(sorted(self.type_ids))),
            tuple(sorted(self.restriction_ids)),
            tuple(sorted(self.restriction_values)),
            self.edition,
        )


class DoorRecordQuery(DoorRecordCategory):
    """Door record filters, version scope and criterion shared across opening sizes."""

    # These identities also come from approved builds. Persisted pattern sets and
    # text-valued tags can exceed the legacy width-range form's input limits.
    type_ids: frozenset[LookupTagId] = frozenset()
    restriction_values: Annotated[
        tuple[tuple[LookupTagId, Literal["exact", "at_most", "at_least"], str], ...], Field(max_length=64)
    ] = ()
    scope: VersionScope = VersionScope.ALL_TIME
    criterion: RecordCriterion = RecordCriterion.SMALLEST

    @model_validator(mode="after")
    def scoped_version(self) -> Self:
        if self.version_id is not None:
            msg = "A regional record follows its version scope. Set the version on the snapshot."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        return self

    @property
    def key(self) -> str:
        # Point lookups use this same publication regardless of which opening they read.
        value = self.model_dump(mode="json", include=set(DoorRecordQuery.model_fields))
        for field in ("type_ids", "restriction_ids", "restriction_values"):
            value[field] = sorted(value[field])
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
) -> LiveDoorRecord:
    """Compare sources already filtered to the requested tags and version."""
    configurations: list[LiveDoorConfiguration] = []
    for source in sorted(sources, key=lambda source: source.candidate.build_id):
        build = source.candidate
        if source.parameterization is None:
            configurations.append(
                LiveDoorConfiguration(
                    len(configurations),
                    build.build_id,
                    None,
                    PointStatus.SUPPORTED,
                    volume=build.fixed_volume,
                    minimum_volume=build.minimum_volume,
                    timing_variants=tuple(variant.values for variant in build.timing_variants),
                    completion_at=build.completion_at,
                )
            )
            continue
        point = NormalizedExpansion.from_source(source.parameterization).evaluate(request.opening)
        if not point.configurations:
            # A document without usable branches describes no opening size. Report
            # it, but do not let it block records it makes no claim about.
            configurations.append(
                LiveDoorConfiguration(
                    len(configurations),
                    build.build_id,
                    None,
                    PointStatus.UNMAPPED,
                    diagnostics=point.diagnostics,
                )
            )
        for configuration in point.configurations:
            branch = source.parameterization.branches[configuration.branch_index]
            date = min((c.completed_at for c in branch.completions if c.opening == request.opening), default=None)
            diagnostics = point.diagnostics + configuration.diagnostics
            if date is None:
                diagnostics += (
                    ExpansionDiagnostic(
                        f"branches[{configuration.branch_index}].completion_time",
                        "unverified_completion",
                        "No verified completion date for this configuration.",
                    ),
                )
            configurations.append(
                LiveDoorConfiguration(
                    len(configurations),
                    build.build_id,
                    configuration.branch_index,
                    configuration.status,
                    parameters=configuration.parameters,
                    volume=configuration.volume,
                    timing_variants=configuration.timing_variants,
                    completion_at=date,
                    diagnostics=diagnostics,
                )
            )

    return resolve_door_configurations(request, tuple(configurations), evaluated_at=evaluated_at)


def resolve_door_configurations(
    request: DoorRecordLookup,
    configurations: tuple[LiveDoorConfiguration, ...],
    *,
    evaluated_at: datetime,
) -> LiveDoorRecord:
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
    return LiveDoorRecord(
        request.opening,
        request.criterion,
        request.version_id,
        evaluated_at,
        build_result,
        result.holder_ids,
        tuple(configurations),
        frontier,
    )
