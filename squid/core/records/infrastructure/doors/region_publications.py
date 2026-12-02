"""Publish complete regional door records within the record worker's transaction."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from sqlalchemy import Select, and_, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload
from whenever import Instant

from squid.core.catalogue.domain.titles import CatalogueName, DoorCategory, RulesTitleFormatter, TitleTag
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.region_computation import ComputedDoorRegions
from squid.core.records.application.doors.region_publications import (
    DoorRegionAttempt,
    DoorRegionPublication,
    PointPublication,
)
from squid.core.records.domain import RecordResolution
from squid.core.records.domain.regions.openings import DoorRegionResult
from squid.core.records.domain.regions.widths import RegionAnalysisStatus
from squid.core.records.models import (
    ComputationRun,
    DoorRegionAttemptRow,
    DoorRegionQuery,
    DoorRegionSnapshot,
)
from squid.core.tags.models import TagDefinition
from squid.core.versions.domain import Edition
from squid.core.versions.models import Version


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
    def capture(cls, item: ComputedDoorRegions) -> _Proof:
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


class PostgresDoorRecordRegions:
    def __init__(self, session: Callable[[], AsyncSession]) -> None:
        self._session = session

    async def registered(self) -> tuple[DoorRecordQuery, ...]:
        """Include retired queries so a new eligible fixed build can revive one."""
        rows = await self._session().scalars(select(DoorRegionQuery.identity_document).order_by(DoorRegionQuery.id))
        return tuple(DoorRecordQuery.model_validate(row) for row in rows)

    async def publish(
        self,
        run: ComputationRun,
        computed: Sequence[ComputedDoorRegions],
        now: Instant,
    ) -> None:
        """Replace every regional record query while the caller holds the door publication lock."""
        session = self._session()
        by_key = {item.query.key: item for item in computed}
        existing = {r.identity_key: r for r in await session.scalars(select(DoorRegionQuery))}
        new_keys = sorted(by_key.keys() - existing.keys())
        if new_keys:
            added = await session.scalars(
                insert(DoorRegionQuery).returning(DoorRegionQuery),
                [
                    {
                        "identity_key": key,
                        "identity_document": by_key[key].query.model_dump(mode="json"),
                        "latest_run_id": run.id,
                        "checked_at": now,
                    }
                    for key in new_keys
                ],
            )
            existing.update((r.identity_key, r) for r in added)
        snapshots: dict[str, dict[str, object]] = {}
        attempts: list[DoorRegionAttemptRow] = []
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
                DoorRegionAttemptRow(
                    query_id=row.id,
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
                DoorRegionAttemptRow(
                    query_id=row.id,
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
                insert(DoorRegionSnapshot).on_conflict_do_nothing(index_elements=[DoorRegionSnapshot.digest]),
                [{"digest": key, "document": value} for key, value in snapshots.items()],
            )
        session.add_all(attempts)
        await session.flush()

    @staticmethod
    def _listing() -> Select[
        DoorRegionQuery, DoorRegionAttemptRow, ComputationRun, DoorRegionAttemptRow, ComputationRun
    ]:
        latest = aliased(DoorRegionAttemptRow)
        publication = aliased(DoorRegionAttemptRow)
        latest_run = aliased(ComputationRun)
        published_run = aliased(ComputationRun)
        return (
            select(DoorRegionQuery, latest, latest_run, publication, published_run)
            .select_from(DoorRegionQuery)
            .join(
                latest,
                and_(
                    latest.query_id == DoorRegionQuery.id,
                    latest.run_id == DoorRegionQuery.latest_run_id,
                ),
            )
            .join(latest_run, latest_run.id == latest.run_id)
            .outerjoin(
                publication,
                and_(
                    publication.query_id == DoorRegionQuery.id,
                    publication.run_id == DoorRegionQuery.published_run_id,
                ),
            )
            .outerjoin(published_run, published_run.id == publication.run_id)
        )

    async def current(self, query: DoorRecordQuery) -> DoorRegionPublication | None:
        rows = await self._session().execute(self._listing().where(DoorRegionQuery.identity_key == query.key))
        row = rows.one_or_none()
        return None if row is None else _publication(*row)

    async def list_current(
        self, *, selector: PageSelector, page_size: int, edition: Edition | None = None
    ) -> Page[DoorRegionPublication]:
        session = self._session()
        live = ~DoorRegionQuery.retired
        if edition is not None:
            live &= DoorRegionQuery.identity_document["edition"].astext == edition
        total = await session.scalar(select(func.count()).select_from(DoorRegionQuery).where(live))
        page = await KeysetOrder("id", DoorRegionQuery.id, DoorRegionQuery.id, descending=False).page(
            session,
            self._listing().where(live),
            selector,
            page_size=page_size,
            total=total or 0,
        )
        publications = tuple(_publication(*row) for row in page.items)
        if not publications:
            return replace(page, items=())
        tag_ids = {tag_id for entry in publications for tag_id in entry.query.type_ids | entry.query.restriction_ids}
        tags = (
            {
                tag.id: tag
                for tag in await session.scalars(
                    select(TagDefinition)
                    .where(TagDefinition.id.in_(tag_ids))
                    .options(selectinload(TagDefinition.translations))
                )
            }
            if tag_ids
            else {}
        )
        version_ids = {
            attempt.version_id
            for entry in publications
            if (attempt := entry.published or entry.latest).version_id is not None
        }
        versions = (
            {
                version.id: version.name
                for version in await session.scalars(select(Version).where(Version.id.in_(version_ids)))
            }
            if version_ids
            else {}
        )
        return replace(
            page,
            items=tuple(
                replace(
                    entry,
                    category_name=_regional_category_name(entry.query, tags),
                    version_label=versions.get(version)
                    if (version := (entry.published or entry.latest).version_id) is not None
                    else None,
                )
                for entry in publications
            ),
        )

    async def history(self, query: DoorRecordQuery, opening: tuple[int, int, int]) -> tuple[PointPublication, ...]:
        rows = await self._session().stream(
            select(DoorRegionAttemptRow, ComputationRun)
            .join(ComputationRun, ComputationRun.id == DoorRegionAttemptRow.run_id)
            .join(DoorRegionQuery, DoorRegionQuery.id == DoorRegionAttemptRow.query_id)
            .where(DoorRegionQuery.identity_key == query.key, DoorRegionAttemptRow.published)
            .order_by(DoorRegionAttemptRow.run_id)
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
    query: DoorRegionQuery,
    latest: DoorRegionAttemptRow,
    run: ComputationRun,
    published: DoorRegionAttemptRow | None,
    published_run: ComputationRun | None,
) -> DoorRegionPublication:
    return DoorRegionPublication(
        DoorRecordQuery.model_validate(query.identity_document),
        _attempt(latest, run),
        _attempt(published, published_run) if published is not None and published_run is not None else None,
        query.checked_at.to_stdlib(),
    )


def _attempt(row: DoorRegionAttemptRow, run: ComputationRun) -> DoorRegionAttempt:
    return DoorRegionAttempt(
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


def _regional_category_name(query: DoorRecordQuery, definitions: dict[int, TagDefinition]) -> CatalogueName:
    groups: dict[str, list[str]] = defaultdict(list)
    tags: list[TitleTag] = []
    thresholds = {id_: (operator, value) for id_, operator, value in query.restriction_values}
    for id_ in sorted(query.type_ids | query.restriction_ids):
        tag = definitions.get(id_)
        if tag is None:
            continue
        role = "pattern" if id_ in query.type_ids else tag.restriction_type or "miscellaneous"
        label = tag.display_name
        if id_ in thresholds:
            operator, value = thresholds[id_]
            comparison = {
                "exact": "=",
                "at_most": "\N{LESS-THAN OR EQUAL TO}",
                "at_least": "\N{GREATER-THAN OR EQUAL TO}",
            }[operator]
            label = f"{label} {comparison} {value}"
        groups[role].append(label)
        tags.append(
            TitleTag(
                role,
                label,
                id_,
                tag.title_rank,
                tuple((item.locale, label.replace(tag.display_name, item.label, 1)) for item in tag.translations),
            )
        )
    return (
        RulesTitleFormatter()
        .format_door(
            DoorCategory(
                wiring_restrictions=tuple(groups["wiring-placement"]),
                animated_restrictions=tuple(groups["animated"]),
                size="",
                types=tuple(groups["pattern"]),
                orientation=query.orientation,
                component_restrictions=tuple(groups["component"]),
                miscellaneous_restrictions=tuple(groups["miscellaneous"]),
                tags=tuple(tags),
                record_opening=True,
            )
        )
        .render()
    )
