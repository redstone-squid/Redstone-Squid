"""Publications of size-independent door competitions and their point histories."""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal, Protocol, Self

from pydantic import Field, model_validator
from pydantic_core import PydanticCustomError

from squid.core.pagination import Page, PageSelector
from squid.core.records.application.live import DoorRecordCategory, LookupTagId
from squid.core.records.domain import CandidateGap, RecordCriterion, VersionScope
from squid.core.records.domain.opening_regions import DoorRegionResult

_INVALID_VALUE = "invalid_value"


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
            msg = "A competition follows its version scope. Set the version on the snapshot."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        return self

    @property
    def key(self) -> str:
        value = self.model_dump(mode="json")
        for field in ("type_ids", "restriction_ids", "restriction_values"):
            value[field] = sorted(value[field])
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class CompetitionAttempt:
    run_id: int
    rules_revision_id: int
    input_generation: int
    version_id: int | None
    captured_at: datetime | None
    checked_at: datetime
    snapshot_digest: str | None
    result: DoorRegionResult | None
    retired: bool


@dataclass(frozen=True, slots=True)
class CompetitionPublication:
    competition: DoorRecordQuery
    latest: CompetitionAttempt
    published: CompetitionAttempt | None
    last_checked_at: datetime


@dataclass(frozen=True, slots=True)
class PointPublication:
    """First publication in a contiguous period with this outcome at the opening."""

    published_at: datetime
    run_id: int
    rules_revision_id: int
    version_id: int | None
    holder_ids: tuple[int, ...]
    tied_ids: tuple[int, ...]
    gaps: tuple[CandidateGap, ...]
    configurations: tuple[tuple[int, int | None], ...]
    retired: bool


class CompetitionReader(Protocol):
    async def registered(self) -> tuple[DoorRecordQuery, ...]: ...

    async def list_current(self, *, selector: PageSelector, page_size: int) -> Page[CompetitionPublication]: ...

    async def current(self, competition: DoorRecordQuery) -> CompetitionPublication | None: ...

    async def history(
        self, competition: DoorRecordQuery, opening: tuple[int, int, int]
    ) -> tuple[PointPublication, ...]: ...
