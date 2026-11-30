"""Read exact door records, regional publications, and their separate timelines."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

import anyio
from pydantic import BaseModel, ConfigDict, Field

from squid.core.actors import ActingContext, application_operation
from squid.core.builds.domain.expansion_evaluation import PointStatus
from squid.core.errors import ServiceUnavailableError
from squid.core.pagination import Page, PageSelector
from squid.core.records.application.competition_publications import (
    CompetitionPublication,
    CompetitionReader,
    DoorCompetition,
    PointPublication,
)
from squid.core.records.application.history import DoorHolderHistory
from squid.core.records.application.live import DoorOpeningCoordinates, DoorRecordLookup, evaluate_door_record
from squid.core.records.application.models import CandidateBuild
from squid.core.records.application.ports import RecordUnitOfWork
from squid.core.records.application.restrictions import matching_restrictions
from squid.core.records.domain import BuildKind, RecordCriterion, RecordFact, VersionScope
from squid.core.records.domain.door_evidence import LiveDoorRecord
from squid.core.unit_of_work import UnitOfWorkFactory


class DoorPointQuery(BaseModel):
    """An opening and the competition to evaluate there. The default is all-time smallest."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    opening: DoorOpeningCoordinates
    competition: DoorCompetition = Field(default_factory=DoorCompetition)


class PointRecordStatus(StrEnum):
    RANKED = "ranked"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    NO_MATCHING_CONFIGURATION = "no_matching_configuration"


@dataclass(frozen=True, slots=True)
class DoorPointResult:
    """Current rank under the record rules and chronology reconstructed from dated evidence.

    Ranked records can have ties or comparison gaps. With no holder, the status
    distinguishes an excluded opening from an unresolved claim or missing metric.
    """

    evaluation: LiveDoorRecord
    status: PointRecordStatus
    history: DoorHolderHistory
    unresolved_membership_ids: tuple[int, ...]
    """Configurations whose claimed domain does not establish membership at this opening."""
    missing_primary_metric_ids: tuple[int, ...]
    """Supported configurations lacking the first comparison field for this criterion."""

    @classmethod
    def evaluate(
        cls, query: DoorPointQuery, version_id: int | None, sources: Sequence[CandidateBuild], at: datetime
    ) -> DoorPointResult:
        competition = query.competition
        values = {tag: (operator, value) for tag, operator, value in competition.restriction_values}
        matches: list[CandidateBuild] = []
        for source in sources:
            if competition.edition not in source.editions or (
                version_id is not None and version_id not in source.version_ids
            ):
                continue
            source = source.for_edition(competition.edition)
            if source.door is None or source.door.orientation != competition.orientation:
                continue
            if source.expansion is None and source.door_opening != query.opening:
                continue
            if frozenset(tag.id for tag in source.types) != competition.type_ids:
                continue
            if (
                matching_restrictions({tag.id: tag for tag in source.restrictions}, competition.restriction_ids, values)
                is not None
            ):
                matches.append(source)
        point = DoorRecordLookup(opening=query.opening, criterion=competition.criterion, version_id=version_id)
        evaluation = evaluate_door_record(point, matches, evaluated_at=at)
        if evaluation.resolution:
            status = PointRecordStatus.RANKED
        elif any(c.membership in (PointStatus.SUPPORTED, PointStatus.UNRESOLVED) for c in evaluation.configurations):
            status = PointRecordStatus.INSUFFICIENT_EVIDENCE
        else:
            status = PointRecordStatus.NO_MATCHING_CONFIGURATION
        primary = competition.criterion.comparison_fields(BuildKind.DOOR)[0]
        missing = tuple(
            c.id
            for c in evaluation.configurations
            if c.membership is PointStatus.SUPPORTED
            and (
                (primary is RecordFact.FIXED_VOLUME and c.volume is None)
                or (primary is RecordFact.COMPLETION_AT and c.completion_at is None)
                or (
                    (primary is RecordFact.OPENING or competition.criterion is RecordCriterion.FRONTIER)
                    and not any(v[0] is not None for v in c.timing_variants)
                )
            )
        )
        unresolved = tuple(c.id for c in evaluation.configurations if c.membership is PointStatus.UNRESOLVED)
        return cls(evaluation, status, DoorHolderHistory.reconstruct(evaluation), unresolved, missing)


class DoorQueryUnitOfWork(RecordUnitOfWork, Protocol):
    @property
    def record_competitions(self) -> CompetitionReader: ...


class DoorRecordQueryService:
    def __init__(self, *, uow_factory: UnitOfWorkFactory[DoorQueryUnitOfWork], concurrency: int = 2) -> None:
        self._uow_factory = uow_factory
        self._limiter = anyio.CapacityLimiter(concurrency)

    @application_operation
    async def lookup(self, query: DoorPointQuery, *, context: ActingContext) -> DoorPointResult:
        """Evaluate all approved competitors at the opening, independently of publication."""
        try:
            self._limiter.acquire_nowait()
        except anyio.WouldBlock as error:
            raise ServiceUnavailableError(context={"reason": "point_capacity"}) from error
        try:
            width, height, depth = query.opening
            async with self._uow_factory() as uow:
                # This first read pins a read-only snapshot. Read the version pin
                # in the same snapshot so a release change cannot mix two scopes.
                sources = await uow.record_candidates.list_for_door_widths(
                    height,
                    depth,
                    query.competition.orientation,
                    None,
                    edition=query.competition.edition,
                    minimum=width,
                    maximum=width,
                )
                version_id = None
                if query.competition.scope is VersionScope.UP_TO_DATE:
                    version_id = await uow.records.active_current_version_id(query.competition.edition)
                    if version_id is None:
                        raise ServiceUnavailableError(context={"reason": "current_version_unset"})
                at = datetime.now(UTC)
            return await anyio.to_thread.run_sync(DoorPointResult.evaluate, query, version_id, sources, at)
        finally:
            self._limiter.release()

    @application_operation
    async def history(self, query: DoorPointQuery, *, context: ActingContext) -> tuple[PointPublication, ...]:
        """Return changes that Squid published at this opening in chronological order."""
        async with self._uow_factory() as uow:
            return await uow.record_competitions.history(query.competition, query.opening)

    @application_operation
    async def list_current(
        self, *, selector: PageSelector, page_size: int, context: ActingContext
    ) -> Page[CompetitionPublication]:
        async with self._uow_factory() as uow:
            return await uow.record_competitions.list_current(selector=selector, page_size=page_size)

    @application_operation
    async def current(self, competition: DoorCompetition, *, context: ActingContext) -> CompetitionPublication | None:
        """Return the latest attempt and last published regions for this competition."""
        async with self._uow_factory() as uow:
            return await uow.record_competitions.current(competition)
