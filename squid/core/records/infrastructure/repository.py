"""PostgreSQL record publication, queries, and recompute queue."""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from itertools import batched, pairwise
from re import fullmatch
from typing import Any, cast, get_args

from pydantic import TypeAdapter
from sqlalchemy import (
    BigInteger,
    ColumnElement,
    Integer,
    Row,
    Select,
    String,
    and_,
    any_,
    case,
    delete,
    exists,
    false,
    func,
    inspect,
    literal,
    not_,
    or_,
    select,
    true,
    union,
    update,
)
from sqlalchemy import (
    cast as sql_cast,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, JSONPATH, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, defer, selectinload
from sqlalchemy.sql.elements import SQLColumnExpression
from sqlalchemy.sql.selectable import CTE, CompoundSelect, ScalarSelect
from whenever import Instant

from squid.core.accounts.models import CreatorAlias
from squid.core.builds.domain import (
    ANY_DOOR_OPENING,
    DOOR_ORIENTATION_NAMES,
    DoorOpeningFilter,
)
from squid.core.builds.domain.expansion import EXPANDABLE, EXPANSION_TAGS
from squid.core.builds.infrastructure.listing import count_opening_choices, door_opening_conditions
from squid.core.builds.models import BuildCredit
from squid.core.errors import NotFoundError, ServiceUnavailableError, ValidationError
from squid.core.events.infrastructure.repository import publish_domain_event
from squid.core.pagination import FIRST_PAGE, Page, PageSelector, offset_page
from squid.core.persistence.paging import KeysetOrder
from squid.core.persistence.queue import ClaimedRowQueue, QueueSpec
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.history import DoorHolderPeriod
from squid.core.records.application.measurements import metric_snapshot
from squid.core.records.application.metrics import holder_metrics
from squid.core.records.application.models import (
    ALL_RECORDS,
    CategoryCandidates,
    ChoiceCount,
    ComputationBatch,
    ComputedRecordResult,
    CreatorCount,
    DoorOpeningSize,
    GroupedRecordResult,
    PriorPublication,
    PublishedRecordResult,
    RebuildSummary,
    RecomputeItem,
    RecordCategoryChoices,
    RecordCategorySort,
    RecordDrift,
    RecordEditionReleases,
    RecordGap,
    RecordHolderChange,
    RecordHolderPeriod,
    RecordLedgerState,
    RecordListFilters,
    RecordListSort,
    RecordNameDiagnostic,
    RecordRelease,
    RecordReleaseAlias,
    RecordReleaseCoverage,
    RecordSibling,
    RecordStatus,
    ReleaseStanding,
    ScopedCategory,
    TagCount,
)
from squid.core.records.application.ports import RecomputeLease, StoredRecord
from squid.core.records.domain import (
    BuildKind,
    Candidate,
    CandidateGap,
    FormattedTitle,
    RecordCriterion,
    RecordFact,
)
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.door_evidence import LiveDoorConfiguration
from squid.core.records.domain.events import FrontierGain, RecordChange, RecordChangeKind, RecordRunPublished
from squid.core.records.domain.frontier import FrontierResolution
from squid.core.records.domain.models import RecomputeTarget
from squid.core.records.infrastructure.catalogue_order import (
    category_door_orientation,
    category_opening_flippable,
    category_order_key,
    category_series,
)
from squid.core.records.infrastructure.doors.region_publications import PostgresDoorRecordRegions
from squid.core.records.infrastructure.fingerprint import record_fingerprint
from squid.core.records.infrastructure.frontier import (
    FRONTIER,
    FRONTIER_HISTORY,
    FrontierPublication,
    build_frontier_history,
)
from squid.core.records.infrastructure.release_timelines import (
    list_release_standings,
    release_outcome_at,
    release_standing,
    replace_release_timelines,
)
from squid.core.records.models import (
    ComputationRun,
    MaterializationSource,
    PublishedCategory,
    Record,
    RecordCategoryMembership,
    RecordChoiceCache,
    RecordDefinition,
    RecordDefinitionTag,
    RecordHolder,
    RecordHolderHistory,
    RecordInputGeneration,
    RecordLedgerEntry,
    RecordRecomputeQueueItem,
    RecordResult,
    RecordTagRole,
    RecordTiedBuild,
    RecordVersionAlias,
    RulesRevision,
)
from squid.core.records.models import RecordDrift as RecordDriftRow
from squid.core.records.timeline_models import TimelineCurrent, TimelineTitle
from squid.core.tags.domain import TagModerationStatus, TagSemanticKind
from squid.core.tags.models import TagAssignment, TagDefinition, TagRelation, TagSlug
from squid.core.versions.domain import Edition
from squid.core.versions.models import Version

# Adopted with the original catalogue rules. Editing the guide does not activate a revision.
RULES_SOURCE_DIGEST = "312af53ee50a0cb0cee37673a763a6072321039777451997acc23cb26a6ba9ac"
_RECORD_CHOICES = TypeAdapter(RecordCategoryChoices)

RANKING_VERSION = "14"
TITLE_FORMAT_VERSION = "5"

RECORD_KINDS = (BuildKind.DOOR, BuildKind.EXTENDER)
"""The build kinds that have records."""

_CATEGORY_FILTER_LIMIT = 1000
"""The most categories or records one query names as bound parameters."""

RECORD_RECOMPUTE_QUEUE_SPEC = QueueSpec(
    name="record_recomputation",
    model=RecordRecomputeQueueItem,
    key=(RecordRecomputeQueueItem.id,),
    available_at=RecordRecomputeQueueItem.available_at,
    enqueued_at=RecordRecomputeQueueItem.enqueued_at,
    claimed_at=RecordRecomputeQueueItem.claimed_at,
    claim_token=RecordRecomputeQueueItem.claim_token,
    attempts=RecordRecomputeQueueItem.attempts,
    last_error=RecordRecomputeQueueItem.last_error,
    # Retry with backoff rather than abandoning a request: otherwise its published
    # records could stay stale indefinitely. A permanent error keeps retrying too.
)


def _id_in(column: SQLColumnExpression[int], ids: Iterable[int]) -> ColumnElement[bool]:
    """Bind a catalogue-sized set of IDs as one parameter."""
    return column == any_(literal(list(ids), type_=ARRAY(BigInteger)))


@dataclass(frozen=True, slots=True)
class _DefinitionWrite:
    """A title definition's mutable presentation and canonical tag membership."""

    criterion: RecordCriterion
    category_key: str
    title: FormattedTitle
    source: MaterializationSource
    tags: tuple[tuple[RecordTagRole, int], ...]

    def values(self, rules_revision_id: int, record_id: int) -> dict[str, object]:
        name = self.title.catalogue_name
        return {
            "rules_revision_id": rules_revision_id,
            "record_id": record_id,
            "first_line": name.formal.first_line,
            "second_line": name.formal.second_line,
            "inline_name": name.inline,
            "title_parts": self.title.parts(),
            "title_diagnostics": [diagnostic.as_dict() for diagnostic in self.title.diagnostics],
            "materialization_source": self.source,
        }

    @property
    def key(self) -> tuple[RecordCriterion, str]:
        return self.criterion, self.category_key


class PostgresRecordRepository:
    """Load candidates and stage record publication in the caller's transaction."""

    def __init__(self, session: Callable[[], AsyncSession]) -> None:
        self._session = session
        self._recompute_queue = ClaimedRowQueue(RECORD_RECOMPUTE_QUEUE_SPEC)
        self.regions = PostgresDoorRecordRegions(session)

    async def active_rules_revision_id(self) -> int:
        """Return the active rules revision, activating it and queuing full recomputes when needed."""
        session = self._session()
        await _advisory_lock(session, "record-rules-revision-activation")
        active_id = (
            await session.execute(
                select(RulesRevision.id)
                .where(RulesRevision.activated_at.is_not(None))
                .order_by(RulesRevision.activated_at.desc(), RulesRevision.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        rules_revision = (
            await session.execute(
                select(RulesRevision).where(
                    RulesRevision.rules_source_digest == RULES_SOURCE_DIGEST,
                    RulesRevision.ranking_version == RANKING_VERSION,
                    RulesRevision.title_format_version == TITLE_FORMAT_VERSION,
                )
            )
        ).scalar_one_or_none()
        if rules_revision is not None and rules_revision.id == active_id:
            return rules_revision.id

        now = Instant.now()
        if rules_revision is None:
            rules_revision = RulesRevision(
                rules_source_digest=RULES_SOURCE_DIGEST,
                ranking_version=RANKING_VERSION,
                title_format_version=TITLE_FORMAT_VERSION,
                activated_at=now,
            )
            session.add(rules_revision)
            await session.flush()
        else:
            rules_revision.activated_at = now
        await session.execute(
            update(RulesRevision)
            .where(RulesRevision.id != rules_revision.id, RulesRevision.activated_at.is_not(None))
            .values(activated_at=None)
        )
        for kind in RECORD_KINDS:
            await _enqueue(session, kind, RecomputeTarget.KIND, "rules_revision_activation")
        return rules_revision.id

    async def catalogue_releases(self, kind: BuildKind) -> dict[int, str]:
        """Include alias targets and releases that have already received public record IDs."""
        release_ids = union(
            select(RecordVersionAlias.version_id).where(RecordVersionAlias.version_id.is_not(None)),
            select(Record.version_id).where(Record.build_kind == kind, Record.version_id.is_not(None)),
        ).subquery()
        releases = await self._session().scalars(
            select(Version).join(release_ids, release_ids.c.version_id == Version.id).order_by(Version.id)
        )
        return {release.id: release.name for release in releases}

    async def list_releases(self) -> tuple[RecordEditionReleases, ...]:
        """List aliases, published releases, and releases with stored standings."""
        session = self._session()
        aliases = (
            await session.execute(
                select(RecordVersionAlias.name, Version)
                .join(Version, Version.id == RecordVersionAlias.version_id)
                .order_by((RecordVersionAlias.name == "up_to_date").desc(), RecordVersionAlias.name)
            )
        ).all()
        releases = (
            await session.scalars(
                select(Version)
                .where(exists().where(PublishedCategory.version_id == Version.id))
                .order_by(Version.major_version.desc(), Version.minor_version.desc(), Version.patch_number.desc())
            )
        ).all()
        standing_releases = (
            await session.scalars(
                select(Version)
                .where(
                    select(TimelineCurrent.id)
                    .join(TimelineTitle, TimelineTitle.id == TimelineCurrent.title_id)
                    .where(
                        TimelineTitle.edition == Version.edition,
                        TimelineCurrent.releases.contains(sql_cast(Version.id, Integer)),
                    )
                    .correlate(Version)
                    .exists()
                )
                .order_by(Version.major_version.desc(), Version.minor_version.desc(), Version.patch_number.desc())
            )
        ).all()
        return tuple(
            RecordEditionReleases(
                edition,
                tuple(
                    RecordReleaseAlias(name, RecordRelease(release.id, *release.number))
                    for name, release in aliases
                    if release.edition == edition
                ),
                tuple(RecordRelease(release.id, *release.number) for release in releases if release.edition == edition),
                tuple(
                    RecordRelease(release.id, *release.number)
                    for release in standing_releases
                    if release.edition == edition
                ),
            )
            for edition in get_args(Edition)
        )

    async def set_version_alias(self, edition: Edition, name: str, version_id: int) -> RecordReleaseAlias:
        """Assign a custom alias and queue publication if its target changed."""
        if fullmatch(r"[a-z][a-z0-9_-]{0,63}", name) is None or name in {"all_time", "up_to_date"}:
            raise ValidationError(context={"reason": "invalid_record_alias", "alias": name})
        session = self._session()
        release = await session.scalar(
            select(Version)
            .where(Version.id == version_id, Version.edition == edition)
            .with_for_update(read=True, key_share=True)
        )
        if release is None:
            raise NotFoundError(context={"version_id": version_id, "edition": edition})
        statement = insert(RecordVersionAlias).values(edition=edition, name=name, version_id=version_id)
        changed = await session.scalar(
            statement.on_conflict_do_update(
                index_elements=[RecordVersionAlias.edition, RecordVersionAlias.name],
                set_={"version_id": version_id},
                where=RecordVersionAlias.version_id.is_distinct_from(version_id),
            ).returning(RecordVersionAlias.version_id)
        )
        if changed is not None:
            for kind in RECORD_KINDS:
                await _enqueue(session, kind, RecomputeTarget.KIND, "record_version_alias_changed")
        return RecordReleaseAlias(name, RecordRelease(release.id, *release.number))

    async def version_alias_id(self, edition: Edition, name: str) -> int | None:
        return await self._session().scalar(
            select(RecordVersionAlias.version_id).where(
                RecordVersionAlias.edition == edition, RecordVersionAlias.name == name
            )
        )

    async def active_current_version_id(self, edition: Edition = "Java") -> int | None:
        return await self.version_alias_id(edition, "up_to_date")

    async def refresh_current_version(self) -> None:
        """Point each edition's up-to-date alias at its newest catalogued release."""
        session = self._session()
        releases = (
            select(Version.id, Version.edition)
            .distinct(Version.edition)
            .order_by(
                Version.edition, Version.major_version.desc(), Version.minor_version.desc(), Version.patch_number.desc()
            )
            .subquery()
        )
        changed = await session.scalars(
            update(RecordVersionAlias)
            .where(
                RecordVersionAlias.name == "up_to_date",
                RecordVersionAlias.edition == releases.c.edition,
                RecordVersionAlias.version_id.is_distinct_from(releases.c.id),
            )
            .values(version_id=releases.c.id)
            .returning(RecordVersionAlias.edition)
        )
        if changed.all():
            for kind in RECORD_KINDS:
                await _enqueue(session, kind, RecomputeTarget.KIND, "current_version_changed")

    async def input_generation(self, kind: BuildKind) -> int:
        return (
            await self._session().execute(
                select(RecordInputGeneration.generation).where(RecordInputGeneration.build_kind == kind)
            )
        ).scalar_one()

    async def prior_publication(self, kind: BuildKind, build_ids: frozenset[int]) -> PriorPublication:
        """Read the kind's live categories and the live categories `build_ids` belong to."""
        session = self._session()
        live = (
            await session.execute(
                select(Record.version_id, Record.category_key)
                .join(RecordResult, RecordResult.record_id == Record.id)
                .where(Record.build_kind == kind)
                .distinct()
            )
        ).all()
        memberships: dict[int, set[ScopedCategory]] = defaultdict(set)
        if build_ids:
            rows = await session.scalars(
                select(RecordCategoryMembership).where(
                    RecordCategoryMembership.build_kind == kind,
                    RecordCategoryMembership.build_ids.overlap(sorted(build_ids)),
                )
            )
            for row in rows:
                for build_id in build_ids.intersection(row.build_ids):
                    memberships[build_id].add((row.version_id, row.category_key))
        return PriorPublication(
            live=frozenset((version_id, key) for version_id, key in live),
            region_queries=await self.regions.registered() if kind is BuildKind.DOOR else (),
            memberships={build_id: frozenset(categories) for build_id, categories in memberships.items()},
        )

    async def release_outcome_at(
        self,
        *,
        kind: BuildKind,
        category_key: str,
        criterion: RecordCriterion,
        version_id: int,
        at: datetime | None = None,
    ) -> dict[str, object] | None:
        return await release_outcome_at(
            self._session(), kind=kind, category_key=category_key, criterion=criterion, version_id=version_id, at=at
        )

    async def get_release_standing(
        self, *, title_id: int, version_id: int, at: datetime | None = None, as_published_at: datetime | None = None
    ) -> ReleaseStanding | None:
        return await release_standing(
            self._session(), title_id=title_id, version_id=version_id, at=at, as_published_at=as_published_at
        )

    async def get_release_coverage(self, record_id: int) -> RecordReleaseCoverage | None:
        rows = (
            await self._session().execute(
                select(TimelineTitle.id, Version)
                .select_from(Record)
                .join(
                    TimelineTitle,
                    and_(
                        TimelineTitle.category_key == Record.category_key,
                        TimelineTitle.build_kind == Record.build_kind,
                        TimelineTitle.base_title == Record.criterion,
                    ),
                )
                .join(TimelineCurrent, TimelineCurrent.title_id == TimelineTitle.id)
                .join(
                    Version,
                    and_(
                        Version.edition == TimelineTitle.edition,
                        TimelineCurrent.releases.contains(sql_cast(Version.id, Integer)),
                    ),
                )
                .where(Record.id == record_id)
                .order_by(Version.major_version.desc(), Version.minor_version.desc(), Version.patch_number.desc())
            )
        ).all()
        if not rows:
            return None
        return RecordReleaseCoverage(
            rows[0][0], tuple(RecordRelease(release.id, *release.number) for _, release in rows)
        )

    async def list_release_standings(
        self,
        *,
        version_id: int,
        kind: BuildKind | None,
        criterion: RecordCriterion | None,
        selector: PageSelector,
        page_size: int,
        opening: DoorOpeningFilter,
    ) -> Page[ReleaseStanding]:
        return await list_release_standings(
            self._session(),
            version_id=version_id,
            kind=kind,
            criterion=criterion,
            selector=selector,
            page_size=page_size,
            opening=opening,
        )

    async def pending_builds(self, kind: BuildKind) -> frozenset[int]:
        builds = await self._session().scalars(
            select(RecordRecomputeQueueItem.build_id).where(
                RecordRecomputeQueueItem.build_kind == kind, RecordRecomputeQueueItem.build_id.is_not(None)
            )
        )
        return frozenset(build_id for build_id in builds if build_id is not None)

    async def record_categories(self, record_ids: frozenset[int]) -> frozenset[ScopedCategory]:
        if not record_ids:
            return frozenset()
        rows = await self._session().execute(
            select(Record.version_id, Record.category_key).where(_id_in(Record.id, record_ids))
        )
        return frozenset((version_id, key) for version_id, key in rows)

    async def publish(self, batch: ComputationBatch) -> RebuildSummary:
        """Publish a batch's affected categories in the caller's transaction.

        Each record in `batch.affected_categories` ends up with the computed result, or
        retires when the batch computed none for it. A record already published
        from a newer input generation is left alone, so a slow batch cannot
        undo a faster, newer one. Unchanged results only record the check.
        Changes of holders and liveness become one `RecordRunPublished` event.
        """
        session = self._session()
        await session.execute(
            select(func.pg_advisory_xact_lock_shared(func.hashtextextended("record-rules-revision-activation", 0)))
        )
        active_revision = await session.scalar(
            select(RulesRevision.id).where(
                RulesRevision.id == batch.rules_revision_id, RulesRevision.activated_at.is_not(None)
            )
        )
        if active_revision is None:
            raise ServiceUnavailableError(context={"reason": "record_rules_changed"})
        await _advisory_lock(session, f"record-publish:{batch.kind.value}")
        frontier_baselined = await session.scalar(
            select(RecordInputGeneration.frontier_baselined).where(RecordInputGeneration.build_kind == batch.kind)
        )
        baseline = not frontier_baselined and not await session.scalar(
            select(
                exists().where(
                    Record.build_kind == batch.kind,
                    or_(Record.retired_at.is_not(None), exists().where(RecordResult.record_id == Record.id)),
                )
            )
        )
        run = ComputationRun(
            rules_revision_id=batch.rules_revision_id,
            build_kind=batch.kind,
            full=batch.full,
            input_generation=batch.input_generation,
        )
        session.add(run)
        await session.flush()

        definitions = await self._ensure_definitions(session, batch)
        computed = {
            definition.record_id: (record, definition)
            for record, definition in zip(batch.records, definitions, strict=True)
        }
        existing = await self._results_in(session, batch.kind, batch.affected_categories)
        record_ids = computed.keys() | existing.keys()
        records = (
            {record.id: record for record in await session.scalars(select(Record).where(_id_in(Record.id, record_ids)))}
            if record_ids
            else {}
        )
        holders = await _holder_snapshots_of(session, tuple(result.id for result in existing.values()))
        populations = await _category_memberships(session, batch.kind, batch.affected_categories)
        previous_sets = {key: frozenset(row.build_ids) for key, row in populations.items()}
        revivals = [
            record.id
            for record in records.values()
            if record.criterion is RecordCriterion.FRONTIER and record.retired_at is not None and record.id in computed
        ]
        last_publications: dict[int, FrontierPublication] = {}
        if revivals:
            rows = await session.execute(
                select(RecordLedgerEntry.record_id, RecordLedgerEntry.frontier)
                .where(_id_in(RecordLedgerEntry.record_id, revivals), RecordLedgerEntry.frontier.is_not(None))
                .distinct(RecordLedgerEntry.record_id)
                .order_by(RecordLedgerEntry.record_id, RecordLedgerEntry.id.desc())
            )
            last_publications = {record_id: FRONTIER.validate_python(document) for record_id, document in rows}

        now = Instant.now()
        changes: list[RecordChange] = []
        drift: list[RecordDriftRow] = []
        ledger: list[RecordLedgerEntry] = []
        updated_categories: dict[str, CategoryCandidates | None] = {}
        changed = retired = 0
        next_sets: dict[ScopedCategory, frozenset[int]] = {}
        newer_categories: set[ScopedCategory] = set()
        for record_id in sorted(record_ids):
            record_rebuild_checkpoint("publishing records")
            record = records[record_id]
            category = (record.version_id, record.category_key)
            if record.input_generation is not None and record.input_generation > batch.input_generation:
                newer_categories.add(category)
                continue
            record.input_generation = batch.input_generation
            result = existing.get(record_id)
            previous_snapshots = holders.get(result.id, {}) if result is not None else {}
            previous = tuple(previous_snapshots)
            previous_members = previous_sets.get(category, frozenset()) if result is not None else frozenset()
            expected = batch.expected_changes is None or category in batch.expected_changes
            old_frontier = FRONTIER.validate_python(result.frontier) if result is not None and result.frontier else None
            previous_points = old_frontier.standings if old_frontier else None
            if record_id not in computed:
                assert result is not None
                if not expected:
                    drift.append(
                        RecordDriftRow(
                            run_id=run.id,
                            record_id=record_id,
                            published=_drift_facts(previous, _stored_gaps(result), previous_members, previous_points),
                            computed={},
                        )
                    )
                await session.delete(result)
                next_sets.setdefault(category, frozenset())
                await session.execute(
                    update(RecordHolderHistory)
                    .where(RecordHolderHistory.record_id == record_id, RecordHolderHistory.held_until.is_(None))
                    .values(held_until=now)
                )
                record.retired_at = now
                updated_categories.setdefault(record.category_key, None)
                retired += 1
                if record.frontier_history is not None:
                    periods = FRONTIER_HISTORY.validate_python(record.frontier_history)
                    record.frontier_history = FRONTIER_HISTORY.dump_python(
                        tuple(replace(p, held_until=now.to_stdlib()) if p.held_until is None else p for p in periods),
                        mode="json",
                    )
                if record.criterion is not RecordCriterion.FRONTIER or frontier_baselined:
                    changes.append(RecordChange(record_id, RecordChangeKind.RETIRED, previous, ()))
                ledger.append(
                    RecordLedgerEntry(
                        record_id=record_id,
                        run_id=run.id,
                        definition_id=result.definition_id,
                        published_at=now,
                        retired=True,
                        holders=[],
                    )
                )
                continue

            computed_record, definition = computed[record_id]
            new_members = frozenset(candidate.build_id for candidate in computed_record.category.candidates)
            next_sets[category] = new_members
            fingerprint = record_fingerprint(computed_record)
            if result is not None and result.fingerprint == fingerprint:
                result.definition_id = definition.id
                result.last_checked_at = now
                if not expected and new_members != previous_members:
                    gaps = computed_record.resolution.gaps
                    drift.append(
                        RecordDriftRow(
                            run_id=run.id,
                            record_id=record_id,
                            published=_drift_facts(previous, gaps, previous_members, previous_points),
                            computed=_drift_facts(
                                computed_record.resolution.holder_ids, gaps, new_members, computed_record.frontier
                            ),
                        )
                    )
                continue

            if not expected:
                drift.append(
                    RecordDriftRow(
                        run_id=run.id,
                        record_id=record_id,
                        published={}
                        if result is None
                        else _drift_facts(previous, _stored_gaps(result), previous_members, previous_points),
                        computed=_drift_facts(
                            computed_record.resolution.holder_ids,
                            computed_record.resolution.gaps,
                            new_members,
                            computed_record.frontier,
                        ),
                    )
                )
            holder_ids = computed_record.resolution.holder_ids
            # A new result always enters the ledger, since it ends a retirement or a gap in coverage.
            enters_ledger = result is None
            frontier = FrontierPublication.from_record(computed_record)
            if result is None:
                result = RecordResult(
                    record_id=record_id, run_id=run.id, definition_id=definition.id, fingerprint=fingerprint
                )
                session.add(result)
                kind = RecordChangeKind.REVIVED if record.retired_at is not None else RecordChangeKind.APPEARED
                if frontier is None:
                    changes.append(RecordChange(record_id, kind, (), holder_ids))
            else:
                await session.execute(delete(RecordHolder).where(RecordHolder.result_id == result.id))
                await session.execute(delete(RecordTiedBuild).where(RecordTiedBuild.result_id == result.id))
                if frontier is None and previous != holder_ids:
                    changes.append(RecordChange(record_id, RecordChangeKind.HOLDERS_CHANGED, previous, holder_ids))
            ledger_frontier = None
            if frontier is not None:
                result.frontier = FRONTIER.dump_python(frontier, mode="json")
                record.frontier_history = FRONTIER_HISTORY.dump_python(computed_record.frontier_history, mode="json")
                ledger_frontier = frontier.ledger()
                enters_ledger |= old_frontier is None or old_frontier.ledger() != ledger_frontier
                if frontier_baselined:
                    previous_entrants = old_frontier or last_publications.get(record_id)
                    frontier_gains = FrontierGain.compare(
                        old_frontier.standings.points if old_frontier else (),
                        frontier.standings.points,
                        ((e.build_id, e.volume, e.timings) for e in previous_entrants.entrants)
                        if previous_entrants
                        else (),
                    )
                    if frontier_gains:
                        changes.append(
                            RecordChange(
                                record_id, RecordChangeKind.FRONTIER_CHANGED, previous, holder_ids, frontier_gains
                            )
                        )
            result.run_id = run.id
            result.definition_id = definition.id
            result.fingerprint = fingerprint
            result.gap_reasons = {
                "missing": [{"build_id": gap.build_id, "field": gap.field} for gap in computed_record.resolution.gaps]
            }
            result.history_complete = computed_record.history_complete
            result.door_evidence = computed_record.door_evidence
            result.computed_at = now
            result.last_checked_at = now
            record.retired_at = None
            updated_categories[record.category_key] = computed_record.category
            changed += 1
            await session.flush()
            published = self._write_holders(session, result, computed_record)
            if frontier is None:
                enters_ledger |= previous_snapshots != {h["build_id"]: h["metric_snapshot"] for h in published}
            if enters_ledger:
                ledger.append(
                    RecordLedgerEntry(
                        record_id=record_id,
                        run_id=run.id,
                        definition_id=definition.id,
                        published_at=now,
                        retired=False,
                        holders=published,
                        frontier=FRONTIER.dump_python(ledger_frontier, mode="json") if ledger_frontier else None,
                    )
                )
            await session.execute(delete(RecordHolderHistory).where(RecordHolderHistory.record_id == record_id))
            await self._write_history(session, record_id, definition.id, computed_record)

        for category, build_ids in next_sets.items():
            if category in newer_categories or build_ids == previous_sets.get(category, frozenset()):
                continue
            row = populations.get(category)
            if row is None:
                version_id, key = category
                session.add(
                    RecordCategoryMembership(
                        build_kind=batch.kind, version_id=version_id, category_key=key, build_ids=sorted(build_ids)
                    )
                )
            elif build_ids:
                row.build_ids = sorted(build_ids)
            else:
                await session.delete(row)
        record_rebuild_checkpoint("saving publication history")
        session.add_all(drift)
        session.add_all(ledger)
        await session.flush()
        await self._publish_categories(session, batch.kind, updated_categories)
        if batch.door_regions is not None and batch.input_generation == await self.input_generation(BuildKind.DOOR):
            await self.regions.publish(run, batch.door_regions, now)
        if batch.release_periods is not None and batch.input_generation == await self.input_generation(batch.kind):
            await replace_release_timelines(session, batch.kind, batch.release_periods, run=run)
        if batch.full and not frontier_baselined:
            await session.execute(
                update(RecordInputGeneration)
                .where(RecordInputGeneration.build_kind == batch.kind)
                .values(frontier_baselined=True)
            )
        if changes:
            await publish_domain_event(
                session, RecordRunPublished(run.id, batch.kind.value, tuple(changes), baseline=baseline)
            )
        return RebuildSummary(
            run_ids=(run.id,),
            records=len(batch.records),
            changed=changed,
            retired=retired,
            with_gaps=sum(bool(record.resolution.gaps) for record in batch.records),
            drift=len(drift),
        )

    @staticmethod
    async def _publish_categories(
        session: AsyncSession,
        kind: BuildKind,
        updated: Mapping[str, CategoryCandidates | None],
    ) -> None:
        # The publisher holds the kind lock. Read the surviving results after generation
        # checks and retirements, including records outside this batch's version.
        for chunk in batched(sorted(updated), _CATEGORY_FILTER_LIMIT, strict=False):
            record_rebuild_checkpoint("publishing categories")
            previous = await session.execute(
                delete(PublishedCategory)
                .where(PublishedCategory.category_key.in_(chunk))
                .returning(
                    PublishedCategory.version_id,
                    PublishedCategory.category_key,
                    PublishedCategory.door_width,
                    PublishedCategory.door_height,
                    PublishedCategory.door_depth,
                    PublishedCategory.catalogue_order,
                )
            )
            # A retirement can leave a different scope live without computing any new result.
            fields = {
                (version, key): ((width, height, depth), order)
                for version, key, width, height, depth, order in previous
            }
            rows = await session.execute(
                select(
                    Record.version_id,
                    Record.category_key,
                    func.array_agg(Record.criterion.distinct()),
                    func.max(RecordResult.computed_at),
                )
                .join(RecordResult, RecordResult.record_id == Record.id)
                .where(Record.build_kind == kind, Record.category_key.in_(chunk))
                .group_by(Record.version_id, Record.category_key)
            )
            categories = []
            for version, key, criteria, changed_at in rows:
                computed = updated[key]
                if computed is None:
                    opening, order = fields[version, key]
                else:
                    axes = computed.dimensions
                    opening = (
                        (axes[0], axes[1], axes[2] if len(axes) == 3 else 1)
                        if kind is BuildKind.DOOR and axes
                        else (None, None, None)
                    )
                    order = [
                        len(computed.identity.restriction_ids),
                        axes[0] if axes else None,
                        axes[1] if len(axes) >= 2 else None,
                        axes[2] if len(axes) == 3 else 1,
                    ]
                categories.append(
                    PublishedCategory(
                        version_id=version,
                        category_key=key,
                        build_kind=kind,
                        door_width=opening[0],
                        door_height=opening[1],
                        door_depth=opening[2],
                        catalogue_order=order,
                        criteria=[criterion.value for criterion in criteria],
                        changed_at=changed_at,
                    )
                )
            session.add_all(categories)

    async def _results_in(
        self, session: AsyncSession, kind: BuildKind, categories: frozenset[ScopedCategory]
    ) -> dict[int, RecordResult]:
        """Load the current results of the records in `categories`."""
        if not categories:
            return {}
        statement = (
            select(RecordResult, Record.version_id, Record.category_key)
            .join(Record, Record.id == RecordResult.record_id)
            .where(Record.build_kind == kind)
            # Publication compares fingerprints and only ever overwrites the evidence.
            .options(defer(RecordResult.door_evidence))
        )
        # A large affected set, such as a full batch, is cheaper to filter here
        # than to send as thousands of bound parameters.
        if len(categories) <= _CATEGORY_FILTER_LIMIT:
            by_version: dict[int | None, list[str]] = defaultdict(list)
            for version_id, key in categories:
                by_version[version_id].append(key)
            statement = statement.where(
                or_(
                    *(
                        and_(Record.version_id.is_not_distinct_from(version_id), Record.category_key.in_(keys))
                        for version_id, keys in by_version.items()
                    )
                )
            )
        rows = await session.execute(statement)
        return {result.record_id: result for result, version_id, key in rows if (version_id, key) in categories}

    @staticmethod
    def _write_holders(
        session: AsyncSession, result: RecordResult, computed: ComputedRecordResult
    ) -> list[dict[str, object]]:
        """Add the result's holder rows and return them as ledger holders."""
        candidates_by_id = {candidate.build_id: candidate for candidate in computed.category.candidates}
        name = computed.title.catalogue_name
        published: list[dict[str, object]] = []
        for build_id in computed.resolution.holder_ids:
            candidate = candidates_by_id[build_id]
            snapshot = metric_snapshot(computed, candidate)
            published.append({"build_id": build_id, "metric_snapshot": snapshot})
            session.add(
                RecordHolder(
                    result_id=result.id,
                    build_id=build_id,
                    rank=1,
                    metric_snapshot=snapshot,
                    title=name.formal.first_line,
                    subtitle=name.formal.second_line,
                    completion_at=_holder_completion(computed, candidate),
                )
            )
        session.add_all(RecordTiedBuild(result_id=result.id, build_id=id) for id in computed.resolution.tied_ids)
        return published

    @staticmethod
    async def _write_history(
        session: AsyncSession, record_id: int, definition_id: int, computed: ComputedRecordResult
    ) -> None:
        candidates_by_id = {candidate.build_id: candidate for candidate in computed.category.candidates}
        chain: list[RecordHolderHistory] = []
        periods = (
            build_frontier_history(computed.frontier_history) if computed.frontier is not None else computed.history
        )
        for period in periods:
            for build_id in period.build_ids:
                history = RecordHolderHistory(
                    record_id=record_id,
                    definition_id=definition_id,
                    build_id=build_id,
                    predecessor_id=None,
                    held_from=Instant(period.held_from),
                    held_until=Instant(period.held_until) if period.held_until is not None else None,
                    metric_snapshot={}
                    if computed.frontier is not None
                    else metric_snapshot(
                        computed,
                        candidates_by_id[build_id],
                        configuration_ids=period.configuration_ids if isinstance(period, DoorHolderPeriod) else None,
                    ),
                )
                session.add(history)
                chain.append(history)
        if chain and computed.frontier is None:
            await session.flush()
            for predecessor, history in pairwise(chain):
                history.predecessor_id = predecessor.id

    async def list_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordGap]:
        """List current results that missing facts could change."""
        session = self._session()
        statement = (
            select(RecordDefinition, RecordResult)
            .options(selectinload(RecordDefinition.record))
            .join(Record, Record.id == RecordDefinition.record_id)
            .join(RecordResult, RecordResult.definition_id == RecordDefinition.id)
            .where(func.jsonb_array_length(RecordResult.gap_reasons["missing"]) > 0)
        )
        if kind is not None:
            statement = statement.where(Record.build_kind == kind)
        rows = (await session.execute(statement)).all()
        return tuple(_gap_from_row(definition, result) for definition, result in rows)

    async def list_title_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordNameDiagnostic]:
        """List current canonical titles containing formatter diagnostics."""
        session = self._session()
        statement = (
            select(RecordDefinition)
            .options(selectinload(RecordDefinition.record))
            .join(Record, Record.id == RecordDefinition.record_id)
            .join(RecordResult, RecordResult.definition_id == RecordDefinition.id)
            .where(RecordDefinition.title_diagnostics != [])
            .order_by(RecordDefinition.id)
        )
        if kind is not None:
            statement = statement.where(Record.build_kind == kind)
        definitions = (await session.execute(statement)).scalars()
        return tuple(
            RecordNameDiagnostic(
                record_id=definition.record_id,
                title=definition.catalogue_name.inline,
                diagnostics=tuple(definition.title_diagnostics),
                build_kind=definition.build_kind,
            )
            for definition in definitions
        )

    async def get_published_record(self, result_id: int) -> PublishedRecordResult | None:
        """Return a current result by its identifier."""
        return await self._active_record(RecordResult.id == result_id)

    async def get_latest_record(self, record_id: int) -> PublishedRecordResult | None:
        """Return the record's current result, or its retired state."""
        if (current := await self._active_record(RecordResult.record_id == record_id)) is not None:
            return current
        session = self._session()
        row = (
            await session.execute(
                select(RecordDefinition, Record.retired_at, _refresh_pending())
                .options(selectinload(RecordDefinition.record).joinedload(Record.version))
                .join(Record, Record.id == RecordDefinition.record_id)
                .where(Record.id == record_id, Record.retired_at.is_not(None))
                .order_by(RecordDefinition.id.desc())
                .limit(1)
            )
        ).one_or_none()
        if row is None:
            return None
        definition, retired_at, pending = row
        assert retired_at is not None
        return PublishedRecordResult(
            result_id=None,
            definition_id=definition.id,
            record_id=record_id,
            catalogue_name=definition.display_name,
            criterion=definition.criterion,
            build_kind=definition.build_kind,
            category_key=definition.category_key,
            holder_build_ids=(),
            computed_at=retired_at.to_stdlib(),
            refresh_pending=pending,
            version_id=definition.version_id,
            release=definition.record.version.name if definition.record.version else None,
            retired_at=retired_at.to_stdlib(),
            frontier_history=FRONTIER_HISTORY.validate_python(definition.record.frontier_history or ()),
        )

    async def get_record_history(self, record_id: int) -> tuple[RecordHolderPeriod, ...]:
        """Return holder periods in order; builds sharing a period are grouped."""
        rows = await self._session().execute(
            select(
                RecordHolderHistory.held_from,
                RecordHolderHistory.held_until,
                RecordHolderHistory.build_id,
                RecordHolderHistory.metric_snapshot,
                Record.build_kind,
            )
            .join(Record, Record.id == RecordHolderHistory.record_id)
            .where(RecordHolderHistory.record_id == record_id)
            .order_by(RecordHolderHistory.held_from, RecordHolderHistory.build_id)
        )
        periods: dict[tuple[Instant, Instant | None], list[int]] = {}
        snapshots: dict[tuple[Instant, Instant | None], tuple[BuildKind, dict[str, object]]] = {}
        for held_from, held_until, build_id, snapshot, kind in rows:
            periods.setdefault((held_from, held_until), []).append(build_id)
            snapshots.setdefault((held_from, held_until), (kind, snapshot))
        return tuple(
            RecordHolderPeriod(
                build_ids=tuple(build_ids),
                held_from=held_from.to_stdlib(),
                held_until=held_until.to_stdlib() if held_until is not None else None,
                metrics=holder_metrics(*snapshots[held_from, held_until]),
            )
            for (held_from, held_until), build_ids in periods.items()
        )

    async def list_ledger(self, record_id: int) -> tuple[RecordLedgerState, ...]:
        """Return what Squid published for the record, oldest first."""
        rows = await self._session().execute(_ledger_states(record_id).order_by(RecordLedgerEntry.id))
        return tuple(_ledger_state(*row) for row in rows)

    async def get_ledger_state_at(self, record_id: int, at: datetime) -> RecordLedgerState | None:
        """Return the state published as of `at`, or None if the record's ledger starts later."""
        row = (
            await self._session().execute(
                _ledger_states(record_id)
                .where(RecordLedgerEntry.published_at <= Instant(at))
                .order_by(RecordLedgerEntry.published_at.desc(), RecordLedgerEntry.id.desc())
                .limit(1)
            )
        ).first()
        return _ledger_state(*row) if row is not None else None

    async def list_siblings(self, record_id: int) -> tuple[RecordSibling, ...]:
        """Return the other records of the record's category, with their latest wording.

        All-time records come first, then releases from newest to oldest.
        """
        record = aliased(Record)
        published = or_(Record.retired_at.is_not(None), exists().where(RecordResult.record_id == Record.id))
        rows = await self._session().execute(
            select(RecordDefinition, Record.retired_at, published)
            .join(Record, Record.id == RecordDefinition.record_id)
            .join(record, (record.build_kind == Record.build_kind) & (record.category_key == Record.category_key))
            .options(selectinload(RecordDefinition.record).joinedload(Record.version))
            .where(record.id == record_id, Record.id != record_id)
            .distinct(Record.criterion, Record.version_id, Record.id)
            .order_by(Record.criterion, Record.version_id, Record.id, RecordDefinition.id.desc())
        )
        # Reversed, this puts all-time records first and then the newest releases.
        ordered = sorted(
            rows, key=lambda row: ((v := row[0].record.version) is None, v.number if v else (0, 0, 0)), reverse=True
        )
        return tuple(
            RecordSibling(
                record_id=definition.record_id,
                catalogue_name=definition.display_name,
                criterion=definition.criterion,
                retired=retired_at is not None,
                published=published,
                version_id=definition.version_id,
                release=definition.record.version.name if definition.record.version else None,
            )
            for definition, retired_at, published in ordered
        )

    async def stored_record(self, record_id: int) -> StoredRecord | None:
        session = self._session()
        record = await session.get(Record, record_id)
        if record is None:
            return None
        definition = await session.scalar(
            select(RecordDefinition)
            .where(RecordDefinition.record_id == record_id)
            .order_by(RecordDefinition.id.desc())
            .limit(1)
        )
        result = await session.scalar(select(RecordResult).where(RecordResult.record_id == record_id))
        holders = await _holders_of(session, (result.id,)) if result is not None else {}
        category = (record.version_id, record.category_key)
        populations = await _category_memberships(session, record.build_kind, frozenset({category})) if result else {}
        membership = populations.get(category)
        return StoredRecord(
            record_id=record_id,
            catalogue_name=definition.catalogue_name if definition else None,
            kind=record.build_kind,
            criterion=record.criterion,
            version_id=record.version_id,
            category_key=record.category_key,
            holder_build_ids=holders.get(result.id, ()) if result is not None else (),
            gaps=_stored_gaps(result) if result is not None else (),
            member_build_ids=tuple(membership.build_ids) if membership else (),
            frontier=FRONTIER.validate_python(result.frontier).standings
            if result is not None and result.frontier
            else None,
        )

    async def list_published_records(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordListSort = RecordListSort.ID,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
    ) -> Page[PublishedRecordResult]:
        """List one page of current results in display order; ties fall back to the result ID."""
        session = self._session()
        listing = await self._filtered(self._published_statement(include_evidence=False), filters)
        page = await _record_order(sort).page(
            session, listing, selector, page_size=page_size, total=await self.count_published_records(filters=filters)
        )
        return replace(page, items=await self._published(page.items, include_evidence=False))

    async def count_published_records(self, *, filters: RecordListFilters = ALL_RECORDS) -> int:
        """Count current results."""
        statement = select(func.count()).select_from(RecordResult).join(Record, Record.id == RecordResult.record_id)
        return await self._session().scalar(await self._filtered(statement, filters)) or 0

    async def list_record_categories(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
    ) -> Page[tuple[PublishedRecordResult, ...]]:
        """List one offset-addressed page of categories, each as its current results in criterion order."""
        session = self._session()
        categories = await self._category_rows(filters, sort)
        total = await session.scalar(select(func.count()).select_from(categories.subquery())) or 0
        order = (
            PublishedCategory.catalogue_order
            if sort is RecordCategorySort.CATALOGUE
            else categories.selected_columns.changed_at.desc()
        )
        offset = selector.offset or 0
        page_rows = await session.execute(
            categories.order_by(order, PublishedCategory.category_key, PublishedCategory.version_id)
            .offset(offset)
            .limit(page_size)
        )
        openings = {
            (version, key): DoorOpeningSize(width, height, depth)
            if width is not None and height is not None and depth is not None
            else None
            for key, width, height, depth, _, version in page_rows
        }
        by_key = await self._grouped_results(openings, filters)
        items = tuple(tuple(by_key[key]) for key in openings if by_key[key])
        return offset_page(items, offset=offset, page_size=page_size, total=total)

    async def list_record_series(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
    ) -> Page[tuple[str, tuple[GroupedRecordResult, ...]]]:
        """List one offset-addressed page of series, each as its key and its categories' results by size.

        A series is the categories that differ only in door opening or extender length. Catalogue
        order puts fewer restrictions first, then larger series; within a series, smaller sizes
        come first. Pass one criterion in `filters`, since a series compares one measurement.
        """
        session = self._session()
        categories = (
            (await self._category_rows(filters, sort))
            .add_columns(
                category_series(PublishedCategory.category_key).label("series"), PublishedCategory.catalogue_order
            )
            .cte()
        )
        series = (
            select(
                categories.c.version_id,
                categories.c.series,
                func.min(categories.c.catalogue_order[1]).label("restrictions"),
                func.count().label("size"),
                func.max(categories.c.changed_at).label("changed_at"),
            )
            .group_by(categories.c.version_id, categories.c.series)
            .subquery()
        )
        order = (
            (series.c.restrictions, series.c.size.desc())
            if sort is RecordCategorySort.CATALOGUE
            else (series.c.changed_at.desc(),)
        )
        order = (*order, series.c.series, series.c.version_id)
        offset = selector.offset or 0
        page = (
            select(
                series.c.version_id,
                series.c.series,
                func.count().over().label("total"),
                func.row_number().over(order_by=order).label("position"),
            )
            .order_by(*order)
            .offset(offset)
            .limit(page_size)
            .subquery()
        )
        members = (
            await session.execute(
                select(
                    categories.c.version_id,
                    categories.c.series,
                    categories.c.category_key,
                    categories.c.door_width,
                    categories.c.door_height,
                    categories.c.door_depth,
                    page.c.total,
                )
                .join_from(
                    page,
                    categories,
                    and_(
                        page.c.series == categories.c.series,
                        true()
                        if _only_all_time(filters)
                        else page.c.version_id.is_not_distinct_from(categories.c.version_id),
                    ),
                )
                .order_by(page.c.position, categories.c.catalogue_order, categories.c.category_key)
            )
        ).all()
        if not members:
            # There is no window count to read when the requested offset skips every series.
            total = await session.scalar(select(func.count()).select_from(series)) or 0
            return offset_page((), offset=offset, page_size=page_size, total=total)
        total = members[0][6]
        openings: dict[ScopedCategory, DoorOpeningSize | None] = {}
        series_of: dict[ScopedCategory, tuple[int | None, str]] = {}
        for version, key, category, width, height, depth, _ in members:
            openings[version, category] = (
                DoorOpeningSize(width, height, depth)
                if width is not None and height is not None and depth is not None
                else None
            )
            series_of[version, category] = (version, key)
        by_key = await self._grouped_results(openings, filters)
        by_series: dict[tuple[int | None, str], list[GroupedRecordResult]] = defaultdict(list)
        for category in openings:
            by_series[series_of[category]].extend(by_key[category])
        items = tuple((key, tuple(records)) for (_, key), records in by_series.items() if records)
        return offset_page(items, offset=offset, page_size=page_size, total=total)

    async def _grouped_results(
        self, openings: Mapping[ScopedCategory, DoorOpeningSize | None], filters: RecordListFilters
    ) -> dict[ScopedCategory, list[GroupedRecordResult]]:
        """Load the current results in `openings`' categories that match `filters`, in criterion order.

        Frontier records keep their points, which their listings show in place of metrics.
        """
        listing = self._published_statement(include_evidence=False, include_frontier=True).where(
            Record.category_key.in_({key for _, key in openings})
        )
        rows = (
            await self._session().execute(
                await self._filtered(listing, replace(filters, door_opening=ANY_DOOR_OPENING))
            )
        ).all()
        by_key: dict[ScopedCategory, list[GroupedRecordResult]] = defaultdict(list)
        records = await self._published(rows, include_evidence=False)
        for record, (_, definition, _) in zip(records, rows, strict=True):
            key = (record.version_id, record.category_key)
            if key in openings:
                category = record.category_key
                by_key[key].append(
                    GroupedRecordResult.of(
                        record,
                        definition.name_for_category(category, record.criterion, omit_criterion=True),
                        definition.name_for_category(category, record.criterion, omit_criterion=True, omit_size=True),
                        door_opening=openings[key],
                    )
                )
        criteria = list(RecordCriterion)
        for results in by_key.values():
            results.sort(key=lambda record: criteria.index(record.criterion))
        return by_key

    async def _category_rows(
        self, filters: RecordListFilters, sort: RecordCategorySort
    ) -> Select[str, int | None, int | None, int | None, Instant, int | None]:
        category = PublishedCategory
        opening = (category.door_width, category.door_height, category.door_depth)
        statement = select(
            category.category_key,
            *opening,
            category.changed_at,
            category.version_id,
        )
        if filters.edition is not None:
            statement = statement.where(category.category_key.endswith(":bedrock") == (filters.edition == "Bedrock"))
        for kind in filters.build_kinds:
            statement = statement.where(category.build_kind == kind)
        statement = statement.where(*_version_conditions(category.version_id, filters))
        statement = statement.where(
            *door_opening_conditions(
                filters.door_opening, *opening, flippable=category_opening_flippable(category.category_key)
            )
        )
        if not filters.narrows_records:
            return statement
        # The publication already records which criteria exist. Only time-based sort
        # needs the latest change to the selected criterion rather than the whole category.
        if (
            sort is RecordCategorySort.CATALOGUE
            and len(filters.criteria) == 1
            and not replace(filters, criteria=()).narrows_records
        ):
            return statement.where(literal(filters.criteria[0].value) == any_(category.criteria))
        # Find the categories with matching results and their latest change.
        matching = (
            await self._filtered(
                select(
                    Record.category_key,
                    Record.version_id,
                    func.max(RecordResult.computed_at).label("changed_at"),
                )
                .join(RecordResult, RecordResult.record_id == Record.id)
                .group_by(Record.category_key, Record.version_id),
                replace(filters, door_opening=ANY_DOOR_OPENING),
            )
        ).subquery()
        return statement.with_only_columns(
            category.category_key,
            *opening,
            matching.c.changed_at,
            category.version_id,
        ).join(
            matching,
            and_(
                matching.c.category_key == category.category_key,
                # In the all-time scope both sides already constrain version_id to NULL.
                true() if _only_all_time(filters) else category.version_id.is_not_distinct_from(matching.c.version_id),
            ),
        )

    async def record_category_choices(
        self, *, filters: RecordListFilters = ALL_RECORDS, use_cache: bool = False
    ) -> RecordCategoryChoices:
        """Optionally reuse default counts for a read unit of work that commits cache fills."""
        default = RecordListFilters(
            edition=filters.edition,
            version="all_time",
            build_kinds=(BuildKind.DOOR,),
            criteria=(RecordCriterion.SMALLEST,),
        )
        if (
            not use_cache
            or filters.edition is None
            or not _only_all_time(filters)
            or replace(filters, version="all_time", version_scopes=()) != default
        ):
            return await self._compute_category_choices(filters)

        session = self._session()
        column = RecordChoiceCache.java if filters.edition == "Java" else RecordChoiceCache.bedrock
        generation, cached = (await session.execute(select(RecordChoiceCache.generation, column))).one()
        if cached is not None:
            return _RECORD_CHOICES.validate_python(cached)

        choices = await self._compute_category_choices(filters)
        # A concurrent invalidation or cache fill wins. Never publish an older snapshot
        # under the new generation.
        await session.execute(
            update(RecordChoiceCache)
            .where(RecordChoiceCache.generation == generation, column.is_(None))
            .values({column: _RECORD_CHOICES.dump_python(choices, mode="json")})
        )
        return choices

    async def _compute_category_choices(self, filters: RecordListFilters) -> RecordCategoryChoices:
        # Keep the aggregates in one statement so PostgreSQL can reuse their input rows.
        # Each count drops its own filter, and kind counts also drop the opening filter.
        def matching_rows(rows: CTE) -> CTE:
            return (
                select(rows)
                .where(
                    rows.c.matches_kind, rows.c.matches_criterion, rows.c.matches_opening, rows.c.matches_orientation
                )
                .cte()
            )

        rows = await self._choice_rows(filters)
        matching = matching_rows(rows)
        tags = _choice_tag_counts(matching, patterns=False if filters.any_pattern_slugs else None)
        patterns = None
        if filters.any_pattern_slugs:
            pattern_matches = matching_rows(await self._choice_rows(replace(filters, any_pattern_slugs=())))
            patterns = _choice_tag_counts(pattern_matches, patterns=True)

        creator_matches = matching
        if filters.creator_name_ids:
            creator_matches = matching_rows(await self._choice_rows(replace(filters, creator_name_ids=())))
        creators = (
            _choice_counts(creator_matches, CreatorAlias.id, CreatorAlias.name)
            .join(BuildCredit, BuildCredit.build_id == creator_matches.c.build_id)
            .join(CreatorAlias, CreatorAlias.id == BuildCredit.alias_id)
            .group_by(CreatorAlias.id)
        )

        door_orientation = category_door_orientation(rows.c.category_key)
        openings = (
            select(
                rows.c.door_width.label("width"),
                rows.c.door_height.label("height"),
                rows.c.door_depth.label("depth"),
                func.coalesce(category_opening_flippable(rows.c.category_key), false()).label("flippable"),
                rows.c.build_id,
            )
            .where(rows.c.matches_kind, rows.c.matches_criterion, rows.c.matches_orientation)
            .subquery()
        )
        statement = select(
            _choice_array(_choice_counts(matching)),
            _choice_array(
                _choice_counts(rows, rows.c.build_kind)
                .where(rows.c.matches_criterion, rows.c.matches_orientation)
                .group_by(rows.c.build_kind)
            ),
            _choice_array(
                _choice_counts(rows, rows.c.criterion)
                .where(rows.c.matches_kind, rows.c.matches_opening, rows.c.matches_orientation)
                .group_by(rows.c.criterion)
            ),
            _choice_array(
                _choice_counts(rows, door_orientation)
                .where(rows.c.matches_kind, rows.c.matches_criterion, rows.c.matches_opening)
                .group_by(door_orientation)
            ),
            _choice_array(tags),
            _choice_array(creators),
            _choice_array(patterns) if patterns is not None else literal(None),
        )
        totals, kinds, criteria, orientations, tags, creators, patterns = (
            await self._session().execute(statement)
        ).one()
        by_orientation = {name: ChoiceCount(records, builds) for name, records, builds in orientations or ()}
        by_criterion = {
            RecordCriterion(criterion): ChoiceCount(records, builds) for criterion, records, builds in criteria or ()
        }
        return RecordCategoryChoices(
            matching=ChoiceCount(*totals[0]),
            kinds={BuildKind(kind): ChoiceCount(records, builds) for kind, records, builds in kinds or ()},
            criteria={criterion: by_criterion[criterion] for criterion in RecordCriterion if criterion in by_criterion},
            openings=await count_opening_choices(self._session(), openings),
            door_orientations={name: by_orientation[name] for name in DOOR_ORIENTATION_NAMES if name in by_orientation},
            tags=tuple(
                sorted(
                    (
                        TagCount(slug, name, records, builds, TagSemanticKind(role), restriction_type)
                        for slug, name, records, builds, role, restriction_type in [*(tags or ()), *(patterns or ())]
                    ),
                    key=_most_builds,
                )
            ),
            creators=tuple(sorted((CreatorCount(*row) for row in creators or ()), key=_most_builds)),
        )

    async def _choice_rows(self, filters: RecordListFilters) -> CTE:
        """Join records to holders once and mark which structural filters each row matches."""
        category = PublishedCategory
        version = (
            category.version_id.is_(None)
            if _only_all_time(filters)
            else category.version_id.is_not_distinct_from(Record.version_id)
        )
        statement = (
            select(
                Record.id.label("record_id"),
                Record.criterion,
                category.category_key,
                category.build_kind,
                category.door_width,
                category.door_height,
                category.door_depth,
                and_(true(), *(category.build_kind == kind for kind in filters.build_kinds)).label("matches_kind"),
                and_(true(), *(Record.criterion == criterion for criterion in filters.criteria)).label(
                    "matches_criterion"
                ),
                and_(
                    true(),
                    *door_opening_conditions(
                        filters.door_opening,
                        category.door_width,
                        category.door_height,
                        category.door_depth,
                        flippable=category_opening_flippable(category.category_key),
                    ),
                ).label("matches_opening"),
                (Record.door_orientation_in(filters.door_orientations) if filters.door_orientations else true()).label(
                    "matches_orientation"
                ),
                RecordHolder.build_id,
            )
            .select_from(Record)
            .join(RecordResult, RecordResult.record_id == Record.id)
            .join(category, and_(category.category_key == Record.category_key, version))
            .outerjoin(RecordHolder, RecordHolder.result_id == RecordResult.id)
        )
        broad = replace(filters, build_kinds=(), criteria=(), door_opening=ANY_DOOR_OPENING, door_orientations=())
        return (await self._filtered(statement, broad)).cte()

    async def list_holder_changes(
        self, *, filters: RecordListFilters = ALL_RECORDS, limit: int
    ) -> tuple[RecordHolderChange, ...]:
        """Return the latest holder changes of live records, newest first.

        An entry counts when it adds a holder the record's previous entry didn't have. A record's
        first entry, or its first after a retirement, counts as new. So do the first entries of
        records published before the ledger existed, though they hold whatever result was current.
        Lost holders and new measurements of the same holders are left out.
        """
        entry = RecordLedgerEntry
        previous = (
            select(
                entry.id,
                func.lag(entry.holders)
                .over(partition_by=entry.record_id, order_by=(entry.published_at, entry.id))
                .label("holders"),
            )
            .join(Record, Record.id == entry.record_id)
            .where(Record.retired_at.is_(None))
            .subquery()
        )
        build_ids = literal("$[*].build_id", JSONPATH)
        holder_ids = func.jsonb_path_query_array(entry.holders, build_ids)
        previous_ids = func.jsonb_path_query_array(previous.c.holders, build_ids)
        statement = (
            select(entry, RecordDefinition, previous.c.holders)
            .join(previous, previous.c.id == entry.id)
            .join(RecordDefinition, RecordDefinition.id == entry.definition_id)
            .join(Record, Record.id == entry.record_id)
            .join(RecordResult, RecordResult.record_id == Record.id)
            .options(selectinload(RecordDefinition.record))
            .where(
                func.jsonb_array_length(entry.holders) > 0,
                # A missing or retired previous entry has no holders, so the record is new.
                or_(
                    func.coalesce(func.jsonb_array_length(previous.c.holders), 0) == 0,
                    not_(previous_ids.op("@>")(holder_ids)),
                ),
            )
            .order_by(entry.published_at.desc(), entry.id.desc())
            .limit(limit)
        )
        rows = await self._session().execute(await self._filtered(statement, filters))
        changes: list[RecordHolderChange] = []
        for change, definition, previous_holders in rows:
            previous_holders = previous_holders or []
            kind = definition.record.build_kind
            changes.append(
                RecordHolderChange(
                    record_id=change.record_id,
                    catalogue_name=definition.display_name,
                    criterion=definition.criterion,
                    build_kind=kind,
                    edition=CategoryIdentity.edition_from_key(definition.category_key),
                    published_at=change.published_at.to_stdlib(),
                    holder_build_ids=tuple(cast(int, holder["build_id"]) for holder in change.holders),
                    previous_holder_build_ids=tuple(cast(int, holder["build_id"]) for holder in previous_holders),
                    metrics=holder_metrics(kind, cast(dict[str, object], change.holders[0]["metric_snapshot"])),
                    previous_metrics=holder_metrics(
                        kind, cast(dict[str, object], previous_holders[0]["metric_snapshot"])
                    )
                    if previous_holders
                    else {},
                )
            )
        return tuple(changes)

    async def _filtered[S: Select[*tuple[Any, ...]]](self, statement: S, filters: RecordListFilters) -> S:
        """Apply list filters to a statement that joins `RecordResult` and `Record`."""
        if filters.edition is not None:
            statement = statement.where(Record.category_key.endswith(":bedrock") == (filters.edition == "Bedrock"))
        for build_kind in filters.build_kinds:
            statement = statement.where(Record.build_kind == build_kind)
        for criterion in filters.criteria:
            statement = statement.where(Record.criterion == criterion)
        statement = statement.where(*_version_conditions(Record.version_id, filters))
        if conditions := door_opening_conditions(
            filters.door_opening,
            PublishedCategory.door_width,
            PublishedCategory.door_height,
            PublishedCategory.door_depth,
            flippable=category_opening_flippable(PublishedCategory.category_key),
        ):
            statement = statement.where(
                select(PublishedCategory.category_key)
                .where(
                    PublishedCategory.version_id.is_not_distinct_from(Record.version_id),
                    PublishedCategory.category_key == Record.category_key,
                    *conditions,
                )
                .exists()
            )
        for status in filters.statuses:
            has_gaps = func.coalesce(func.jsonb_array_length(RecordResult.gap_reasons["missing"]), 0) > 0
            statement = statement.where(has_gaps if status is RecordStatus.UNRESOLVED else not_(has_gaps))
        kinds = await self._tag_kinds(filters.tag_ids, filters.tag_slugs)
        if kinds is None:
            # A slug names at most one tag, so an unknown slug matches nothing.
            return statement.where(false())
        tag_ids = [tag_id for tag_id, kind in kinds.items() if kind is not TagSemanticKind.SHOWCASE]
        for tag_id, kind in kinds.items():
            if kind is TagSemanticKind.SHOWCASE:
                statement = statement.where(_holder_has_tag(tag_id))
        has_expansion_subtype = (
            select(RecordDefinitionTag.tag_id)
            .join(TagDefinition, TagDefinition.id == RecordDefinitionTag.tag_id)
            .where(
                RecordDefinitionTag.definition_id == RecordResult.definition_id,
                TagDefinition.stable_key.in_(EXPANSION_TAGS - {EXPANDABLE}),
                ~TagDefinition.withdrawn,
            )
            .correlate(RecordResult)
            .exists()
        )
        for tag_id in dict.fromkeys(tag_ids):
            matches = RecordResult.matches_tag(tag_id)
            if not filters.exact_tags:
                generic_expansion = (
                    select(TagDefinition.id)
                    .where(TagDefinition.id == tag_id, TagDefinition.stable_key == EXPANDABLE, ~TagDefinition.withdrawn)
                    .exists()
                )
                matches = or_(
                    matches, and_(Record.build_kind == BuildKind.DOOR, generic_expansion, has_expansion_subtype)
                )
            statement = statement.where(matches)
        if filters.any_pattern_slugs:
            patterns = await self._tag_kinds((), filters.any_pattern_slugs, partial=True) or {}
            statement = statement.where(or_(false(), *(RecordResult.matches_tag(tag_id) for tag_id in patterns)))
            tag_ids.extend(patterns)
        if filters.exact_tags:
            statement = statement.where(RecordResult.only_tags(tag_ids))
        if filters.unrestricted:
            statement = statement.where(
                ~select(RecordDefinitionTag.tag_id)
                .where(RecordDefinitionTag.definition_id == RecordResult.definition_id)
                .correlate(RecordResult)
                .exists()
            )
        for creator_name_id in filters.creator_name_ids:
            statement = statement.where(
                select(RecordHolder.build_id)
                .join(BuildCredit, BuildCredit.build_id == RecordHolder.build_id)
                .where(RecordHolder.result_id == RecordResult.id, BuildCredit.alias_id == creator_name_id)
                .correlate(RecordResult)
                .exists()
            )
        if filters.door_orientations:
            statement = statement.where(Record.door_orientation_in(filters.door_orientations))
        return statement

    async def _tag_kinds(
        self, tag_ids: Sequence[int], slugs: Sequence[str], *, partial: bool = False
    ) -> dict[int, TagSemanticKind] | None:
        """Each tag named by ID or current or former slug, with its kind.

        Unknown tags are dropped when `partial`; otherwise any unknown tag returns None.
        """
        if not tag_ids and not slugs:
            return {}
        session = self._session()
        by_slug = dict(
            (
                await session.execute(
                    select(TagSlug.slug, TagSlug.tag_id).where(TagSlug.slug.in_(slugs), TagSlug.tag_id.is_not(None))
                )
            )
            .tuples()
            .all()
        )
        wanted = list(dict.fromkeys([*tag_ids, *(tag_id for tag_id in by_slug.values() if tag_id is not None)]))
        found = dict(
            (
                await session.execute(
                    select(TagDefinition.id, TagDefinition.semantic_kind).where(TagDefinition.id.in_(wanted))
                )
            )
            .tuples()
            .all()
        )
        if not partial and (len(by_slug) < len(set(slugs)) or len(found) < len(wanted)):
            return None
        return {tag_id: found[tag_id] for tag_id in wanted if tag_id in found}

    @staticmethod
    def _published_statement(
        *, include_evidence: bool, include_frontier: bool = False
    ) -> Select[RecordResult, RecordDefinition, bool]:
        """Select published results; without evidence, `include_frontier` still loads frontier points."""
        statement = (
            select(RecordResult, RecordDefinition, _refresh_pending())
            .options(selectinload(RecordDefinition.record).joinedload(Record.version))
            .join(RecordDefinition, RecordDefinition.id == RecordResult.definition_id)
            .join(Record, Record.id == RecordResult.record_id)
        )
        return (
            statement
            if include_evidence
            else statement.options(
                defer(RecordResult.door_evidence),
                *(() if include_frontier else (defer(RecordResult.frontier),)),
                selectinload(RecordDefinition.record).defer(Record.frontier_history),
            )
        )

    async def _active_record(self, condition: ColumnElement[bool]) -> PublishedRecordResult | None:
        rows = (await self._session().execute(self._published_statement(include_evidence=True).where(condition))).all()
        records = await self._published(rows, include_evidence=True)
        return records[0] if records else None

    async def _published(
        self, rows: Sequence[Row[RecordResult, RecordDefinition, bool]], *, include_evidence: bool
    ) -> tuple[PublishedRecordResult, ...]:
        if not rows:
            return ()
        session = self._session()
        result_ids = [result.id for result, _definition, _pending in rows]
        holders = await _holders_of(session, result_ids)
        tied_rows = (
            await session.execute(
                select(RecordTiedBuild.result_id, RecordTiedBuild.build_id)
                .where(_id_in(RecordTiedBuild.result_id, result_ids))
                .order_by(RecordTiedBuild.result_id, RecordTiedBuild.build_id)
            )
        ).all()
        tied: dict[int, list[int]] = {}
        for tied_result_id, build_id in tied_rows:
            tied.setdefault(tied_result_id, []).append(build_id)
        # The first holder's snapshot, which co-holders match on the criterion.
        snapshots = dict(
            (
                await session.execute(
                    select(RecordHolder.result_id, RecordHolder.metric_snapshot)
                    .where(_id_in(RecordHolder.result_id, result_ids))
                    .distinct(RecordHolder.result_id)
                    .order_by(RecordHolder.result_id, RecordHolder.rank, RecordHolder.build_id)
                )
            )
            .tuples()
            .all()
        )
        since = dict(
            (
                await session.execute(
                    select(RecordHolderHistory.record_id, func.min(RecordHolderHistory.held_from))
                    .where(
                        _id_in(
                            RecordHolderHistory.record_id, [result.record_id for result, _definition, _pending in rows]
                        ),
                        RecordHolderHistory.held_until.is_(None),
                    )
                    .group_by(RecordHolderHistory.record_id)
                )
            )
            .tuples()
            .all()
        )
        return tuple(
            PublishedRecordResult(
                result_id=result.id,
                definition_id=definition.id,
                record_id=definition.record_id,
                catalogue_name=definition.display_name,
                criterion=definition.criterion,
                build_kind=definition.build_kind,
                category_key=definition.category_key,
                holder_build_ids=holders.get(result.id, ()),
                tied_build_ids=tuple(tied.get(result.id, ())),
                gaps=_stored_gaps(result),
                computed_at=result.computed_at.to_stdlib(),
                last_checked_at=result.last_checked_at.to_stdlib(),
                refresh_pending=pending,
                version_id=definition.version_id,
                release=definition.record.version.name if definition.record.version else None,
                door_evidence=result.door_evidence if include_evidence else None,
                frontier=publication.standings if publication else None,
                frontier_configurations=publication.configurations if publication else None,
                frontier_history=FRONTIER_HISTORY.validate_python(definition.record.frontier_history or ())
                if include_evidence
                else (),
                metrics={}
                if definition.criterion is RecordCriterion.FRONTIER
                else holder_metrics(definition.build_kind, snapshots.get(result.id, {})),
                holder_since=held_from.to_stdlib() if (held_from := since.get(result.record_id)) is not None else None,
            )
            for result, definition, pending in rows
            for publication in (
                # Series listings load frontier points without the rest of the evidence.
                FRONTIER.validate_python(result.frontier)
                if "frontier" not in inspect(result).unloaded and result.frontier
                else None,
            )
        )

    async def list_requested_categories(self, kind: BuildKind) -> Sequence[CategoryIdentity]:
        """Return exact categories previously accepted through public lookup."""
        session = self._session()
        keys = (
            await session.execute(
                select(Record.category_key)
                .join(RecordDefinition, RecordDefinition.record_id == Record.id)
                .where(
                    Record.build_kind == kind,
                    RecordDefinition.materialization_source == MaterializationSource.PUBLIC_LOOKUP,
                )
                .distinct()
            )
        ).scalars()
        identities: list[CategoryIdentity] = []
        for key in keys:
            identity = CategoryIdentity.from_key(key)
            if identity is not None:
                identities.append(identity)
        return tuple(identities)

    async def save_requested_category(
        self,
        rules_revision_id: int,
        category: CategoryIdentity,
        titles: Mapping[RecordCriterion, FormattedTitle],
    ) -> int:
        """Persist an accepted category in every maintained scope and queue its records."""
        session = self._session()
        releases = await self.catalogue_releases(category.kind)
        edition_releases = await session.scalars(
            select(Version.id).where(Version.edition == category.edition, Version.id.in_(releases)).order_by(Version.id)
        )
        queued = 0
        for version_id in (None, *edition_releases):
            definitions = await self._write_definitions(
                session,
                rules_revision_id=rules_revision_id,
                kind=category.kind,
                version_id=version_id,
                writes=tuple(
                    _DefinitionWrite(
                        criterion,
                        category.key,
                        title,
                        MaterializationSource.PUBLIC_LOOKUP,
                        tuple((RecordTagRole.RESTRICTION, tag_id) for tag_id in category.restriction_ids),
                    )
                    for criterion, title in titles.items()
                ),
            )
            # One record item recomputes every criterion of its category.
            if definitions:
                await _enqueue(
                    session,
                    category.kind,
                    RecomputeTarget.RECORD,
                    "requested_category",
                    record_id=definitions[0].record_id,
                )
            queued += len(definitions)
        return queued

    async def request_record_recompute(self, record_id: int) -> bool:
        session = self._session()
        kind = await session.scalar(select(Record.build_kind).where(Record.id == record_id))
        if kind is None:
            return False
        await _enqueue(session, kind, RecomputeTarget.RECORD, "requested", record_id=record_id)
        return True

    async def request_full_recompute(self, kinds: Sequence[BuildKind], *, target: RecomputeTarget) -> None:
        for kind in kinds:
            await _enqueue(self._session(), kind, target, "requested")

    async def claim_recompute(self, *, limit: int) -> RecomputeLease:
        """Claim ready items of one kind that no other worker is processing.

        The caller must commit the claims before computing. Expired claims become
        eligible again through the shared queue visibility timeout.
        """
        session = self._session()
        # Serialize claimers so two cannot both find a kind idle and claim it.
        await _advisory_lock(session, "record-recompute-claim")
        await self.refresh_current_version()
        queue = RecordRecomputeQueueItem
        busy = select(queue.build_kind).where(queue.claimed_at.is_not(None), not_(self._recompute_queue.reclaimable()))
        kind = await session.scalar(
            select(queue.build_kind)
            .where(self._recompute_queue.ready(), queue.build_kind.not_in(busy))
            .order_by(queue.available_at, queue.id)
            .limit(1)
        )
        if kind is None:
            return RecomputeLease(kind=None)
        rows = await self._recompute_queue.claim(limit=limit, where=(queue.build_kind == kind,), session=session)
        targets = {row.target for row in rows}
        return RecomputeLease(
            kind=kind,
            claim_tokens=tuple(self._recompute_queue.token_of(row) for row in rows),
            full=bool(targets & {RecomputeTarget.KIND, RecomputeTarget.BACKSTOP}),
            backstop=RecomputeTarget.BACKSTOP in targets,
            builds=frozenset(row.build_id for row in rows if row.build_id is not None),
            records=frozenset(row.record_id for row in rows if row.record_id is not None),
        )

    async def complete_recompute(self, lease: RecomputeLease) -> None:
        """Acknowledge only items whose claim tokens still match this lease.

        Enqueueing resets an item's claim; reclaiming gives it a new token. Either
        change prevents this acknowledgement from deleting the newer work.
        """
        await self._recompute_queue.complete_batch(lease.claim_tokens, session=self._session())

    async def fail_recompute(self, lease: RecomputeLease, error: str) -> None:
        """Release the failed leases this worker still owns for a later retry."""
        await self._recompute_queue.fail_batch(lease.claim_tokens, error=error, session=self._session())

    async def list_recompute_queue(self, *, selector: PageSelector, page_size: int) -> Page[RecomputeItem]:
        queue = RecordRecomputeQueueItem
        session = self._session()
        total = await session.scalar(select(func.count()).select_from(queue))
        page = await KeysetOrder("oldest", queue.enqueued_at, queue.id, descending=False).page(
            session, select(queue), selector, page_size=page_size, total=total or 0
        )
        return replace(
            page,
            items=tuple(
                RecomputeItem(
                    id=row.id,
                    kind=row.build_kind,
                    target=row.target,
                    build_id=row.build_id,
                    record_id=row.record_id,
                    reasons=tuple(row.reasons),
                    enqueued_at=row.enqueued_at.to_stdlib(),
                    attempts=row.attempts,
                    last_error=row.last_error,
                    claimed=row.claimed_at is not None,
                )
                for row in page.items
            ),
        )

    async def list_drift(self, *, selector: PageSelector = FIRST_PAGE, page_size: int) -> Page[RecordDrift]:
        order = KeysetOrder("newest", RecordDriftRow.id, RecordDriftRow.id, descending=True)
        page = await order.page(
            self._session(),
            select(RecordDriftRow, RecordDefinition).outerjoin(
                RecordDefinition, RecordDefinition.id == RecordDefinition.latest_id(RecordDriftRow.record_id)
            ),
            selector,
            page_size=page_size,
            total=await self._session().scalar(select(func.count()).select_from(RecordDriftRow)) or 0,
        )
        return replace(
            page,
            items=tuple(
                RecordDrift(
                    id=row.id,
                    record_id=row.record_id,
                    catalogue_name=definition.catalogue_name if definition else None,
                    run_id=row.run_id,
                    detected_at=row.detected_at.to_stdlib(),
                    published=row.published,
                    computed=row.computed,
                )
                for row, definition in page.items
            ),
        )

    async def _ensure_definitions(self, session: AsyncSession, batch: ComputationBatch) -> tuple[RecordDefinition, ...]:
        """Write the definitions of a batch's records, returned in record order."""
        by_scope: dict[int | None, list[int]] = defaultdict(list)
        for index, computed in enumerate(batch.records):
            by_scope[computed.version_id].append(index)
        definitions: list[RecordDefinition | None] = [None] * len(batch.records)
        for version_id, indexes in by_scope.items():
            record_rebuild_checkpoint("writing record definitions")
            written = await self._write_definitions(
                session,
                rules_revision_id=batch.rules_revision_id,
                kind=batch.kind,
                version_id=version_id,
                writes=tuple(
                    _DefinitionWrite(
                        batch.records[index].criterion,
                        batch.records[index].category.identity.key,
                        batch.records[index].title,
                        MaterializationSource(batch.records[index].category.source),
                        tuple(
                            (RecordTagRole.RESTRICTION, tag_id)
                            for tag_id in batch.records[index].category.identity.restriction_ids
                        ),
                    )
                    for index in indexes
                ),
            )
            for index, definition in zip(indexes, written, strict=True):
                definitions[index] = definition
        return tuple(definition for definition in definitions if definition is not None)

    async def _write_definitions(
        self,
        session: AsyncSession,
        *,
        rules_revision_id: int,
        kind: BuildKind,
        version_id: int | None,
        writes: Sequence[_DefinitionWrite],
    ) -> tuple[RecordDefinition, ...]:
        """Persist one scope in bulk, preserving stable IDs and explicit public requests."""
        if not writes:
            return ()
        # Sort conflict keys consistently so concurrent lookups acquire row locks in the same order.
        ordered = sorted({write.key: write for write in writes}.values(), key=lambda write: write.key)
        scope_values: dict[str, object] = {"build_kind": kind, "version_id": version_id}
        identities = [
            dict(scope_values, criterion=write.criterion, category_key=write.category_key) for write in ordered
        ]
        # RETURNING enables SQLAlchemy's paged insertmanyvalues path instead of one statement
        # per definition. Passing parameter rows separately keeps large catalogues below bind limits.
        await session.execute(
            insert(Record).on_conflict_do_nothing(constraint="record_titles_identity_key").returning(Record.id),
            identities,
        )
        categories = await session.scalars(
            select(Record).where(
                Record.build_kind == kind,
                Record.version_id.is_not_distinct_from(version_id),
                Record.criterion.in_({write.criterion for write in ordered}),
                Record.category_key
                == any_(literal(sorted({write.category_key for write in ordered}), type_=ARRAY(String))),
            )
        )
        record_ids = {(row.criterion, row.category_key): row.id for row in categories}
        statement = insert(RecordDefinition)
        statement = statement.on_conflict_do_update(
            constraint="title_definitions_identity_key",
            set_={
                "title": statement.excluded.title,
                "inline_name": statement.excluded.inline_name,
                "title_parts": statement.excluded.title_parts,
                "subtitle": statement.excluded.subtitle,
                "title_diagnostics": statement.excluded.title_diagnostics,
                "materialization_source": case(
                    (
                        statement.excluded.materialization_source == MaterializationSource.PUBLIC_LOOKUP,
                        statement.excluded.materialization_source,
                    ),
                    else_=RecordDefinition.materialization_source,
                ),
            },
        ).returning(RecordDefinition)
        definitions = await session.scalars(
            statement,
            [write.values(rules_revision_id, record_ids[write.key]) for write in ordered],
            execution_options={"render_nulls": True},
        )
        by_category = {row.record_id: row for row in definitions}
        by_key = {key: by_category[record_id] for key, record_id in record_ids.items() if record_id in by_category}
        tags = {
            (by_key[write.key].id, tag_role, tag_id): order
            for write in ordered
            for order, (tag_role, tag_id) in enumerate(write.tags)
        }
        if tags:
            await session.execute(
                insert(RecordDefinitionTag).on_conflict_do_nothing().returning(RecordDefinitionTag.definition_id),
                [
                    {
                        "definition_id": definition_id,
                        "tag_role": tag_role,
                        "tag_id": tag_id,
                        "display_order": order,
                    }
                    for (definition_id, tag_role, tag_id), order in sorted(tags.items())
                ],
            )
        return tuple(by_key[write.key] for write in writes)


def _holder_configurations(computed: ComputedRecordResult, build_id: int) -> tuple[LiveDoorConfiguration, ...]:
    if computed.door_evidence is None:
        return ()
    evaluation = computed.door_evidence.evaluation
    ids = set(evaluation.holder_configuration_ids)
    return tuple(c for c in evaluation.configurations if c.id in ids and c.build_id == build_id)


def _holder_completion(computed: ComputedRecordResult, candidate: Candidate) -> Instant | None:
    if computed.door_evidence is None:
        return Instant(candidate.completion_at) if candidate.completion_at is not None else None
    dates = {c.completion_at for c in _holder_configurations(computed, candidate.build_id)}
    date = next(iter(dates)) if len(dates) == 1 else None
    return Instant(date) if date is not None else None


def _stored_gaps(result: RecordResult) -> tuple[CandidateGap, ...]:
    missing = result.gap_reasons.get("missing", [])
    entries = cast(list[object], missing) if isinstance(missing, list) else []
    return tuple(
        CandidateGap(build_id, RecordFact(field))
        for entry in entries
        if isinstance(entry, Mapping)
        and isinstance(build_id := entry.get("build_id"), int)
        and isinstance(field := entry.get("field"), str)
        and field in RecordFact
    )


def _gap_from_row(definition: RecordDefinition, result: RecordResult) -> RecordGap:
    gaps = _stored_gaps(result)
    return RecordGap(
        record_id=definition.record_id,
        catalogue_name=definition.display_name,
        criterion=definition.criterion,
        build_ids=tuple(gap.build_id for gap in gaps),
        fields=tuple(gap.field for gap in gaps),
        build_kind=definition.build_kind,
    )


def _as_datetime(value: Instant | None) -> datetime | None:
    return value.to_stdlib() if value is not None else None


async def _advisory_lock(session: AsyncSession, key: str) -> None:
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))


async def _enqueue(
    session: AsyncSession,
    kind: BuildKind,
    target: RecomputeTarget,
    reason: str,
    *,
    record_id: int | None = None,
) -> None:
    """Queue work, merging it into a pending item with the same scope and resetting its claim."""
    match target:
        case RecomputeTarget.KIND:
            scope_key = kind.value
        case RecomputeTarget.RECORD:
            scope_key = f"{kind.value}:record:{record_id}"
        case _:
            scope_key = f"{kind.value}:{target.value}"
    statement = insert(RecordRecomputeQueueItem).values(
        scope_key=scope_key, build_kind=kind, target=target, record_id=record_id, reasons=[reason]
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[RecordRecomputeQueueItem.scope_key],
            set_={
                "reasons": func.jsonb_build_array(reason),
                "enqueued_at": func.now(),
                "available_at": func.now(),
                "attempts": 0,
                "claimed_at": None,
                "claim_token": None,
                "last_error": None,
            },
        )
    )


def _choice_counts(rows: CTE, *columns: SQLColumnExpression[Any]) -> Select[*tuple[Any, ...]]:
    return select(
        *columns, func.count(rows.c.record_id.distinct()), func.count(rows.c.build_id.distinct())
    ).select_from(rows)


def _choice_array(statement: Select[*tuple[Any, ...]] | CompoundSelect[Any]) -> ScalarSelect[Any]:
    rows = statement.subquery()
    return select(func.jsonb_agg(func.jsonb_build_array(*rows.c), type_=JSONB)).scalar_subquery()


def _choice_tag_counts(rows: CTE, *, patterns: bool | None) -> Select[*tuple[Any, ...]] | CompoundSelect[Any]:
    keys = select(rows.c.category_key, rows.c.build_kind).distinct().cte()
    # Publication writes the same restriction IDs into the category key and the
    # result definition. Read the identity once per category, across release scopes.
    types = select(
        keys.c.category_key,
        func.unnest(func.string_to_array(func.substring(keys.c.category_key, r"\|t\[([0-9,]*)\]"), ","))
        .cast(BigInteger)
        .label("tag_id"),
    )
    restrictions = select(
        keys.c.category_key,
        func.unnest(func.string_to_array(func.substring(keys.c.category_key, r":r\[([0-9,]*)\]:p\["), ","))
        .cast(BigInteger)
        .label("tag_id"),
        keys.c.build_kind,
    ).cte()
    subtypes = select(TagDefinition.id).where(
        TagDefinition.stable_key.in_(EXPANSION_TAGS - {EXPANDABLE}), ~TagDefinition.withdrawn
    )
    expandable = (
        select(restrictions.c.category_key, TagDefinition.id)
        .join_from(restrictions, TagDefinition, TagDefinition.stable_key == EXPANDABLE)
        .where(restrictions.c.build_kind == BuildKind.DOOR, restrictions.c.tag_id.in_(subtypes))
    )
    tagged = union(types, select(restrictions.c.category_key, restrictions.c.tag_id), expandable).subquery()
    columns = (TagDefinition.slug, TagDefinition.display_name)
    roles = (TagDefinition.semantic_kind, TagDefinition.restriction_type)
    published = (TagDefinition.moderation_status == TagModerationStatus.APPROVED, ~TagDefinition.withdrawn)
    record_tags = (
        _choice_counts(rows, *columns)
        .add_columns(*roles)
        .join(tagged, tagged.c.category_key == rows.c.category_key)
        .join(TagDefinition, TagDefinition.id == tagged.c.tag_id)
        .where(*published)
        .group_by(TagDefinition.id)
    )
    if patterns is True:
        return record_tags.where(TagDefinition.semantic_kind == TagSemanticKind.PATTERN)
    if patterns is False:
        record_tags = record_tags.where(TagDefinition.semantic_kind != TagSemanticKind.PATTERN)
    showcase_tags = (
        _choice_counts(rows, *columns)
        .add_columns(*roles)
        .join(TagAssignment, TagAssignment.build_id == rows.c.build_id)
        .join(TagDefinition, TagDefinition.id == TagAssignment.tag_id)
        .where(*published, TagDefinition.semantic_kind == TagSemanticKind.SHOWCASE)
        .group_by(TagDefinition.id)
    )
    return record_tags.union_all(showcase_tags)


def _most_builds(choice: TagCount | CreatorCount) -> tuple[int, int, str]:
    return (-choice.builds, -choice.records, choice.name)


def _holder_has_tag(tag_id: int) -> ColumnElement[bool]:
    """Whether a current holder's build of the correlated result carries `tag_id` or a subtype of it."""
    return (
        select(RecordHolder.build_id)
        .join(TagAssignment, TagAssignment.build_id == RecordHolder.build_id)
        .where(
            RecordHolder.result_id == RecordResult.id,
            TagAssignment.tag_id.in_(
                TagRelation.subtype_ids(select(TagDefinition.id).where(TagDefinition.id == tag_id))
            ),
        )
        .correlate(RecordResult)
        .exists()
    )


def _version_conditions(
    version_id: SQLColumnExpression[int | None], filters: RecordListFilters
) -> tuple[ColumnElement[bool], ...]:
    keys = (filters.version,) if filters.version is not None else filters.version_scopes
    return tuple(RecordVersionAlias.matches(version_id, key) for key in keys)


def _only_all_time(filters: RecordListFilters) -> bool:
    if filters.version is not None:
        return filters.version == "all_time"
    return bool(filters.version_scopes) and all(key == "all_time" for key in filters.version_scopes)


def _record_order(sort: RecordListSort) -> KeysetOrder:
    """Return the keyset order a record listing displays in."""
    match sort:
        case RecordListSort.CATEGORY:
            key = category_order_key(Record.category_key.expression) + func.lower(RecordDefinition.inline_name)
            return KeysetOrder(sort, key, RecordResult.id, descending=False)
        case RecordListSort.ID:
            return KeysetOrder(sort, RecordResult.id, RecordResult.id, descending=True)
        case RecordListSort.RECENTLY_CHANGED:
            return KeysetOrder(sort, RecordResult.computed_at, RecordResult.id, descending=True)
        case RecordListSort.TITLE:
            title = func.lower(RecordDefinition.inline_name, type_=String)
            return KeysetOrder(sort, title, RecordResult.id, descending=False)


def _refresh_pending() -> ColumnElement[bool]:
    """Whether the record's kind has queued work that could still change it."""
    return exists().where(RecordRecomputeQueueItem.build_kind == Record.build_kind).label("refresh_pending")


async def _holders_of(session: AsyncSession, result_ids: Sequence[int]) -> dict[int, tuple[int, ...]]:
    if not result_ids:
        return {}
    rows = await session.execute(
        select(RecordHolder.result_id, RecordHolder.build_id)
        .where(_id_in(RecordHolder.result_id, result_ids))
        .order_by(RecordHolder.result_id, RecordHolder.rank, RecordHolder.build_id)
    )
    holders: dict[int, list[int]] = defaultdict(list)
    for result_id, build_id in rows:
        holders[result_id].append(build_id)
    return {result_id: tuple(build_ids) for result_id, build_ids in holders.items()}


def _ledger_states(record_id: int) -> Select[RecordLedgerEntry, RecordDefinition, BuildKind]:
    return (
        select(RecordLedgerEntry, RecordDefinition, Record.build_kind)
        .join(RecordDefinition, RecordDefinition.id == RecordLedgerEntry.definition_id)
        .join(Record, Record.id == RecordLedgerEntry.record_id)
        .where(RecordLedgerEntry.record_id == record_id)
    )


def _ledger_state(entry: RecordLedgerEntry, definition: RecordDefinition, kind: BuildKind) -> RecordLedgerState:
    publication = FRONTIER.validate_python(entry.frontier) if entry.frontier else None
    return RecordLedgerState(
        frontier=publication.standings if publication else None,
        frontier_candidates=publication.entrants if publication else (),
        published_at=entry.published_at.to_stdlib(),
        retired=entry.retired,
        build_ids=tuple(cast(int, holder["build_id"]) for holder in entry.holders),
        inline_name=definition.catalogue_name.inline,
        metrics=holder_metrics(kind, cast(dict[str, object], entry.holders[0]["metric_snapshot"]))
        if entry.holders and publication is None
        else {},
    )


async def _holder_snapshots_of(
    session: AsyncSession, result_ids: Sequence[int]
) -> dict[int, dict[int, dict[str, object]]]:
    """Map each result to its holders' metric snapshots, in rank order."""
    if not result_ids:
        return {}
    rows = await session.execute(
        select(RecordHolder.result_id, RecordHolder.build_id, RecordHolder.metric_snapshot)
        .where(_id_in(RecordHolder.result_id, result_ids))
        .order_by(RecordHolder.result_id, RecordHolder.rank, RecordHolder.build_id)
    )
    holders: dict[int, dict[int, dict[str, object]]] = defaultdict(dict)
    for result_id, build_id, snapshot in rows:
        holders[result_id][build_id] = snapshot
    return holders


async def _category_memberships(
    session: AsyncSession, kind: BuildKind, categories: frozenset[ScopedCategory]
) -> dict[ScopedCategory, RecordCategoryMembership]:
    model = RecordCategoryMembership
    by_version: dict[int | None, list[str]] = defaultdict(list)
    for version_id, key in categories:
        by_version[version_id].append(key)
    populations = {}
    for version_id, keys in by_version.items():
        for chunk in batched(keys, _CATEGORY_FILTER_LIMIT, strict=False):
            rows = await session.scalars(
                select(model).where(
                    model.build_kind == kind,
                    model.version_id.is_not_distinct_from(version_id),
                    model.category_key.in_(chunk),
                )
            )
            populations.update(((row.version_id, row.category_key), row) for row in rows)
    return populations


def _drift_facts(
    holder_ids: Sequence[int],
    gaps: Sequence[CandidateGap],
    members: frozenset[int],
    frontier: FrontierResolution | None = None,
) -> dict[str, object]:
    return {
        "holder_build_ids": list(holder_ids),
        "gaps": [{"build_id": gap.build_id, "field": gap.field.value} for gap in gaps],
        "member_build_ids": sorted(members),
        **({"frontier_points": [asdict(point) for point in frontier.points]} if frontier else {}),
    }
