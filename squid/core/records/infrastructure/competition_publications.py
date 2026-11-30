"""Publish complete door competitions within the record worker's transaction."""

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from sqlalchemy import Select, and_, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from whenever import Instant

from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.records.application.competition import ComputedDoorCompetition
from squid.core.records.application.competition_publications import (
    CompetitionAttempt,
    CompetitionPublication,
    DoorRecordQuery,
    PointPublication,
)
from squid.core.records.domain import RecordResolution
from squid.core.records.domain.opening_regions import DoorRegionResult
from squid.core.records.domain.regions import RegionAnalysisStatus
from squid.core.records.models import (
    ComputationRun,
    DoorCompetitionAttempt,
    DoorCompetitionSnapshot,
    DoorRecordCompetition,
)


def _digest(document: object) -> str:
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class _Proof:
    sources: dict[str, object]
    source_digest: str
    result: dict[str, object]
    check_digest: str
    publication_digest: str

    @classmethod
    def capture(cls, item: ComputedDoorCompetition) -> _Proof:
        entrants = [s.model_dump(mode="json") for s in sorted(item.sources, key=lambda s: s.build_id)]
        sources: dict[str, object] = {"schema_version": 1, "sources": entrants}
        source_digest = _digest(sources)
        result = item.result.model_dump(mode="json")
        result_digest = _digest(result)
        # A changed losing build can warrant a fresh proof of the same winners.
        # Winning formulas are part of what was published, even if the regions are identical.
        winners = {holder for region in item.result.regions for holder in region.holder_ids}
        winning_evidence = [source for source in entrants if source["build_id"] in winners]
        return cls(
            sources,
            source_digest,
            result,
            _digest((result_digest, source_digest)),
            _digest((result_digest, winning_evidence)),
        )


class PostgresDoorCompetitions:
    def __init__(self, session: Callable[[], AsyncSession]) -> None:
        self._session = session

    async def registered(self) -> tuple[DoorRecordQuery, ...]:
        """Include retired competitions so a new eligible fixed build can revive one."""
        rows = await self._session().scalars(
            select(DoorRecordCompetition.identity_document).order_by(DoorRecordCompetition.id)
        )
        return tuple(DoorRecordQuery.model_validate(row) for row in rows)

    async def publish(
        self,
        run: ComputationRun,
        computed: Sequence[ComputedDoorCompetition],
        now: Instant,
    ) -> None:
        """Replace every regional competition while the caller holds the door publication lock."""
        session = self._session()
        by_key = {item.competition.key: item for item in computed}
        existing = {r.identity_key: r for r in await session.scalars(select(DoorRecordCompetition))}
        new_keys = sorted(by_key.keys() - existing.keys())
        if new_keys:
            added = await session.scalars(
                insert(DoorRecordCompetition).returning(DoorRecordCompetition),
                [
                    {
                        "identity_key": key,
                        "identity_document": by_key[key].competition.model_dump(mode="json"),
                        "latest_run_id": run.id,
                        "checked_at": now,
                    }
                    for key in new_keys
                ],
            )
            existing.update((r.identity_key, r) for r in added)
        snapshots: dict[str, dict[str, object]] = {}
        attempts: list[DoorCompetitionAttempt] = []
        proofs: dict[tuple[int, int], _Proof] = {}
        for key, item in by_key.items():
            # Discovery shares these objects when different restrictions select identical entrants.
            identity = (id(item.sources), id(item.result))
            if identity not in proofs:
                proofs[identity] = _Proof.capture(item)
            proof = proofs[identity]
            row = existing[key]
            row.checked_at = now
            row.retired = False
            latest = _digest((run.rules_revision_id, item.version_id, proof.check_digest))
            if latest == row.latest_fingerprint:
                continue
            fingerprint = _digest((run.rules_revision_id, item.version_id, proof.publication_digest))
            published = item.result.status is RegionAnalysisStatus.EXACT and row.published_fingerprint != fingerprint
            snapshots[proof.source_digest] = proof.sources
            row.latest_fingerprint = latest
            row.latest_run_id = run.id
            if published:
                row.published_run_id = run.id
                row.published_fingerprint = fingerprint
            attempts.append(
                DoorCompetitionAttempt(
                    competition_id=row.id,
                    run_id=run.id,
                    checked_at=now,
                    captured_at=Instant(item.captured_at),
                    version_id=item.version_id,
                    snapshot_digest=proof.source_digest,
                    result=proof.result,
                    published=published,
                    retired=False,
                )
            )

        for key in existing.keys() - by_key.keys():
            row = existing[key]
            if row.retired:
                continue
            row.retired = True
            row.checked_at = now
            row.published_run_id = row.latest_run_id = run.id
            row.latest_fingerprint = row.published_fingerprint = None
            attempts.append(
                DoorCompetitionAttempt(
                    competition_id=row.id,
                    run_id=run.id,
                    checked_at=now,
                    captured_at=None,
                    version_id=None,
                    snapshot_digest=None,
                    result=None,
                    published=True,
                    retired=True,
                )
            )

        if snapshots:
            await session.execute(
                insert(DoorCompetitionSnapshot).on_conflict_do_nothing(index_elements=[DoorCompetitionSnapshot.digest]),
                [{"digest": key, "document": value} for key, value in snapshots.items()],
            )
        session.add_all(attempts)
        await session.flush()

    @staticmethod
    def _listing() -> Select[
        DoorRecordCompetition, DoorCompetitionAttempt, ComputationRun, DoorCompetitionAttempt, ComputationRun
    ]:
        latest = aliased(DoorCompetitionAttempt)
        publication = aliased(DoorCompetitionAttempt)
        latest_run = aliased(ComputationRun)
        published_run = aliased(ComputationRun)
        return (
            select(DoorRecordCompetition, latest, latest_run, publication, published_run)
            .select_from(DoorRecordCompetition)
            .join(
                latest,
                and_(
                    latest.competition_id == DoorRecordCompetition.id,
                    latest.run_id == DoorRecordCompetition.latest_run_id,
                ),
            )
            .join(latest_run, latest_run.id == latest.run_id)
            .outerjoin(
                publication,
                and_(
                    publication.competition_id == DoorRecordCompetition.id,
                    publication.run_id == DoorRecordCompetition.published_run_id,
                ),
            )
            .outerjoin(published_run, published_run.id == publication.run_id)
        )

    async def current(self, competition: DoorRecordQuery) -> CompetitionPublication | None:
        rows = await self._session().execute(
            self._listing().where(DoorRecordCompetition.identity_key == competition.key)
        )
        row = rows.one_or_none()
        return None if row is None else _publication(*row)

    async def list_current(self, *, selector: PageSelector, page_size: int) -> Page[CompetitionPublication]:
        session = self._session()
        total = await session.scalar(
            select(func.count()).select_from(DoorRecordCompetition).where(~DoorRecordCompetition.retired)
        )
        page = await KeysetOrder("id", DoorRecordCompetition.id, DoorRecordCompetition.id, descending=False).page(
            session,
            self._listing().where(~DoorRecordCompetition.retired),
            selector,
            page_size=page_size,
            total=total or 0,
        )
        return replace(page, items=tuple(_publication(*row) for row in page.items))

    async def history(
        self, competition: DoorRecordQuery, opening: tuple[int, int, int]
    ) -> tuple[PointPublication, ...]:
        rows = await self._session().stream(
            select(DoorCompetitionAttempt, ComputationRun)
            .join(ComputationRun, ComputationRun.id == DoorCompetitionAttempt.run_id)
            .join(DoorRecordCompetition, DoorRecordCompetition.id == DoorCompetitionAttempt.competition_id)
            .where(DoorRecordCompetition.identity_key == competition.key, DoorCompetitionAttempt.published)
            .order_by(DoorCompetitionAttempt.run_id)
        )
        history: list[PointPublication] = []
        previous = None
        async for attempt, run in rows:
            region = None if attempt.result is None else DoorRegionResult.model_validate(attempt.result).at(opening)
            resolution = region.resolution if region is not None else RecordResolution()
            configurations = region.configurations if region is not None else ()
            state = (attempt.retired, attempt.version_id, resolution, configurations)
            if state != previous:
                history.append(
                    PointPublication(
                        attempt.checked_at.to_stdlib(),
                        run.id,
                        run.rules_revision_id,
                        attempt.version_id,
                        resolution.holder_ids,
                        resolution.tied_ids,
                        resolution.gaps,
                        configurations,
                        attempt.retired,
                    )
                )
                previous = state
        return tuple(history)


def _publication(
    competition: DoorRecordCompetition,
    latest: DoorCompetitionAttempt,
    run: ComputationRun,
    published: DoorCompetitionAttempt | None,
    published_run: ComputationRun | None,
) -> CompetitionPublication:
    return CompetitionPublication(
        DoorRecordQuery.model_validate(competition.identity_document),
        _attempt(latest, run),
        _attempt(published, published_run) if published is not None and published_run is not None else None,
        competition.checked_at.to_stdlib(),
    )


def _attempt(row: DoorCompetitionAttempt, run: ComputationRun) -> CompetitionAttempt:
    return CompetitionAttempt(
        row.run_id,
        run.rules_revision_id,
        run.input_generation,
        row.version_id,
        row.captured_at.to_stdlib() if row.captured_at else None,
        row.checked_at.to_stdlib(),
        row.snapshot_digest,
        DoorRegionResult.model_validate(row.result) if row.result is not None else None,
        row.retired,
    )
