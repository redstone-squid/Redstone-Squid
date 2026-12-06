"""PostgreSQL record publication, queries, and recompute queue."""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from itertools import batched
from operator import itemgetter
from re import fullmatch
from typing import Any, cast, get_args

from sqlalchemy import (
    BigInteger,
    ColumnElement,
    Integer,
    Select,
    String,
    and_,
    any_,
    case,
    exists,
    false,
    func,
    literal,
    not_,
    or_,
    select,
    text,
    union,
    update,
)
from sqlalchemy import (
    cast as sql_cast,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONPATH, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import SQLColumnExpression
from sqlalchemy.sql.selectable import ScalarSelect
from whenever import Instant

from squid.core.accounts.models import CreatorAlias
from squid.core.builds.domain import (
    ANY_DOOR_OPENING,
    DOOR_ORIENTATION_NAMES,
    FLIPPABLE_ORIENTATIONS,
    DoorOpeningFilter,
    RestrictionTypeLiteral,
)
from squid.core.builds.domain.opening_filter import suggested_openings
from squid.core.builds.infrastructure.listing import door_opening_conditions
from squid.core.builds.models import BuildCredit
from squid.core.errors import NotFoundError, ServiceUnavailableError, ValidationError
from squid.core.events.infrastructure.repository import publish_domain_event
from squid.core.pagination import FIRST_PAGE, Page, PageSelector, offset_page
from squid.core.persistence.paging import KeysetOrder
from squid.core.persistence.queue import ClaimedRowQueue, QueueSpec
from squid.core.records.application.computation.batch import ComputationBatch, RebuildSummary
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.snapshots import PriorPublication
from squid.core.records.application.inspection import RecomputeItem, RecordDrift, RecordGap, RecordNameDiagnostic
from squid.core.records.application.metrics import holder_metrics
from squid.core.records.application.ports import RecomputeLease, StoredRecord
from squid.core.records.application.read_models import (
    ALL_RECORDS,
    DoorOpeningSize,
    GroupedStanding,
    RecordCategoryChoices,
    RecordCategorySort,
    RecordCriterionTab,
    RecordEditionReleases,
    RecordFilterOption,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
    RecordReleaseAlias,
    ReleaseRun,
)
from squid.core.records.application.standings import RecordStatus, StandingOutcome, TitleStanding
from squid.core.records.domain import (
    BuildKind,
    CandidateGap,
    FormattedTitle,
    RecordCriterion,
    RecordFact,
    RecordVersionShortcut,
)
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ScopedCategory
from squid.core.records.domain.events import RecordChangeKind, RecordRunPublished
from squid.core.records.domain.frontier import FrontierResolution
from squid.core.records.domain.models import RELEASE_KEY, RecomputeTarget, RecordRelease
from squid.core.records.infrastructure.categories import category_ids
from squid.core.records.infrastructure.doors.region_publications import PostgresDoorRecordRegions
from squid.core.records.infrastructure.reads import (
    current_rows,
    describe_standings,
    release_ids,
    release_runs,
    standing_rows,
    title_criteria,
    title_definitions,
    title_standing,
)
from squid.core.records.infrastructure.release_timelines import replace_release_timelines
from squid.core.records.models import (
    ComputationRun,
    MaterializationSource,
    RecordCategoryMembership,
    RecordDefinition,
    RecordDefinitionTag,
    RecordInputGeneration,
    RecordRecomputeQueueItem,
    RecordTagRole,
    RecordVersionAlias,
    RulesRevision,
)
from squid.core.records.models import RecordDrift as RecordDriftRow
from squid.core.records.timeline_models import (
    RecordCategory,
    TimelineCurrent,
    TimelineOutcome,
    TimelineOutcomeBuild,
    TimelinePublication,
    TimelinePublishedOutcome,
    TimelineTitle,
)
from squid.core.tags.domain import TagModerationStatus, TagSemanticKind
from squid.core.tags.domain.keys import EXPANDABLE, EXPANSION_TAGS
from squid.core.tags.models import TagAssignment, TagDefinition, TagRelation, TagSlug
from squid.core.versions.domain import Edition
from squid.core.versions.models import Version

# Adopted with the original catalogue rules. Editing the guide does not activate a revision.
RULES_SOURCE_DIGEST = "312af53ee50a0cb0cee37673a763a6072321039777451997acc23cb26a6ba9ac"

RANKING_VERSION = "14"
TITLE_FORMAT_VERSION = "6"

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
    category: CategoryIdentity
    category_id: int
    title: FormattedTitle
    source: MaterializationSource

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
    def key(self) -> tuple[RecordCriterion, int]:
        return self.criterion, self.category_id

    @property
    def tags(self) -> tuple[tuple[RecordTagRole, int], ...]:
        return tuple((RecordTagRole.RESTRICTION, tag_id) for tag_id in self.category.restriction_ids)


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
        """Return the releases whose category members are kept: alias targets, current or former."""
        targets = union(
            select(RecordVersionAlias.version_id).where(RecordVersionAlias.version_id.is_not(None)),
            select(RecordCategoryMembership.version_id).where(
                RecordCategoryMembership.build_kind == kind, RecordCategoryMembership.version_id.is_not(None)
            ),
        ).subquery()
        releases = await self._session().scalars(
            select(Version).join(targets, targets.c.version_id == Version.id).order_by(Version.id)
        )
        return {release.id: release.name for release in releases}

    async def list_releases(self) -> tuple[RecordEditionReleases, ...]:
        """List each edition's aliases and the releases with current standings."""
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
        """Read the kind's live categories and the live categories `build_ids` belong to.

        A category is live in a catalogue scope while one of its titles has a current standing there.
        """
        session = self._session()
        releases = await self.catalogue_releases(kind)
        live: set[ScopedCategory] = set()
        for category, ranges in await session.execute(
            select(RecordCategory, TimelineCurrent.releases)
            .join(TimelineTitle, TimelineTitle.category_id == RecordCategory.id)
            .join(TimelineCurrent, TimelineCurrent.title_id == TimelineTitle.id)
            .where(TimelineTitle.build_kind == kind)
            .distinct()
        ):
            identity = category.identity
            if ranges is None:
                live.add((None, identity))
            else:
                live.update((id_, identity) for id_ in release_ids(ranges) if id_ in releases)
        memberships: dict[int, set[ScopedCategory]] = defaultdict(set)
        if build_ids:
            rows = await session.execute(
                select(RecordCategoryMembership, RecordCategory)
                .join(RecordCategory, RecordCategory.id == RecordCategoryMembership.category_id)
                .where(
                    RecordCategoryMembership.build_kind == kind,
                    RecordCategoryMembership.build_ids.overlap(sorted(build_ids)),
                )
            )
            for row, category in rows:
                for build_id in build_ids.intersection(row.build_ids):
                    memberships[build_id].add((row.version_id, category.identity))
        return PriorPublication(
            live=frozenset(live),
            region_queries=await self.regions.registered() if kind is BuildKind.DOOR else (),
            memberships={build_id: frozenset(categories) for build_id, categories in memberships.items()},
        )

    async def get_title_standing(
        self, title_id: int, version: str, *, at: datetime | None = None, as_published_at: datetime | None = None
    ) -> TitleStanding | None:
        return await title_standing(
            self._session(), title_id=title_id, version=version, at=at, as_published_at=as_published_at
        )

    async def list_release_runs(self, title_id: int) -> tuple[ReleaseRun, ...]:
        return await release_runs(self._session(), title_id)

    async def list_title_criteria(self, title_id: int) -> tuple[RecordCriterionTab, ...]:
        return await title_criteria(self._session(), title_id)

    async def refresh_pending(self, kind: BuildKind) -> bool:
        return bool(await self._session().scalar(select(exists().where(RecordRecomputeQueueItem.build_kind == kind))))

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
        categories = await self._session().scalars(
            select(RecordCategory)
            .join(TimelineTitle, TimelineTitle.category_id == RecordCategory.id)
            .where(_id_in(TimelineTitle.id, record_ids))
        )
        return frozenset((None, category.identity) for category in categories)

    async def publish(self, batch: ComputationBatch) -> RebuildSummary:
        """Publish a batch's affected categories in the caller's transaction.

        The titles of `batch.affected_categories` take the batch's release periods;
        a title without periods retires. A category a newer input generation already
        published is left alone, so a slow batch cannot undo a faster, newer one.
        Each scope's category members are kept for later affected sets. A backstop
        batch records drift for scopes outside `batch.expected_changes`. Changed
        standings become one `RecordRunPublished` event.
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
        # The first publication after the timeline was emptied establishes holders without announcing them.
        baseline = not frontier_baselined and not await session.scalar(
            select(exists().where(TimelineTitle.build_kind == batch.kind))
        )
        run = ComputationRun(
            rules_revision_id=batch.rules_revision_id,
            build_kind=batch.kind,
            full=batch.full,
            input_generation=batch.input_generation,
        )
        session.add(run)
        await session.flush()

        affected = {category for _, category in batch.affected_categories}
        ids = await category_ids(
            session, batch.kind, {*affected, *(record.category.identity for record in batch.records)}
        )
        newer_titles = select(TimelineTitle.category_id).where(
            TimelineTitle.build_kind == batch.kind, TimelineTitle.input_generation > batch.input_generation
        )
        if not batch.full:
            newer_titles = newer_titles.where(
                TimelineTitle.category_id == any_(literal(sorted(ids[c] for c in affected), type_=ARRAY(BigInteger)))
            )
        newer_ids = set(await session.scalars(newer_titles.distinct()))
        newer = {category for category, id_ in ids.items() if id_ in newer_ids}
        categories = frozenset(category for category in batch.affected_categories if category[1] not in newer)
        records = tuple(record for record in batch.records if record.category.identity not in newer)
        definitions = await self._write_definitions(
            session,
            rules_revision_id=batch.rules_revision_id,
            kind=batch.kind,
            writes=[
                _DefinitionWrite(
                    record.criterion,
                    record.category.identity,
                    ids[record.category.identity],
                    record.title,
                    MaterializationSource(record.category.source),
                )
                for record in records
            ],
        )
        memberships = await _category_memberships(session, categories, ids)
        members: dict[ScopedCategory, frozenset[int]] = dict.fromkeys(categories, frozenset())
        for record in records:
            members[record.version_id, record.category.identity] = frozenset(
                candidate.build_id for candidate in record.category.candidates
            )
        drift: list[RecordDriftRow] = []
        if batch.expected_changes is not None:
            unexpected = categories - batch.expected_changes
            published = await _published_standings(session, unexpected, ids)
            computed = {
                (record.version_id, record.category.identity, record.criterion): record
                for record in records
                if (record.version_id, record.category.identity) in unexpected
            }
            for scope in published.keys() | computed.keys():
                version_id, key, criterion = scope
                standing = published.get(scope)
                record = computed.get(scope)
                title_id = standing[0] if standing is not None else definitions[criterion, ids[key]].record_id
                old: dict[str, object] = {}
                new: dict[str, object] = {}
                if standing is not None:
                    outcome = standing[1]
                    previous = memberships.get((version_id, key))
                    old = _drift_facts(
                        outcome.holder_build_ids,
                        outcome.gaps,
                        frozenset(previous.build_ids) if previous is not None else frozenset(),
                        outcome.frontier,
                    )
                if record is not None:
                    new = _drift_facts(
                        record.resolution.holder_ids, record.resolution.gaps, members[version_id, key], record.frontier
                    )
                if old != new:
                    drift.append(
                        RecordDriftRow(
                            run_id=run.id, record_id=title_id, version_id=version_id, published=old, computed=new
                        )
                    )
        record_rebuild_checkpoint("saving category members")
        for (version_id, key), build_ids in members.items():
            row = memberships.get((version_id, key))
            if row is None:
                if build_ids:
                    session.add(
                        RecordCategoryMembership(
                            build_kind=batch.kind,
                            version_id=version_id,
                            category_id=ids[key],
                            build_ids=sorted(build_ids),
                        )
                    )
            elif not build_ids:
                await session.delete(row)
            elif frozenset(row.build_ids) != build_ids:
                row.build_ids = sorted(build_ids)
        session.add_all(drift)
        await session.flush()
        if batch.door_regions is not None and batch.input_generation == await self.input_generation(BuildKind.DOOR):
            await self.regions.publish(run, batch.door_regions, now=Instant.now())
        # A title spans every scope of its category, so a newer publication in any
        # scope leaves the whole category to that batch.
        restore_all_time = await session.scalar(
            select(exists().where(RecordRecomputeQueueItem.scope_key == f"{batch.kind.value}:all-time-repair"))
        )
        changes = await replace_release_timelines(
            session,
            batch.kind,
            batch.release_periods,
            None if batch.full else affected,
            skip=newer,
            run=run,
            frontier_baselined=bool(frontier_baselined),
            restore_all_time=bool(restore_all_time),
        )
        if batch.full and not frontier_baselined:
            await session.execute(
                update(RecordInputGeneration)
                .where(RecordInputGeneration.build_kind == batch.kind)
                .values(frontier_baselined=True)
            )
        if changes:
            await publish_domain_event(
                session, RecordRunPublished(run.id, batch.kind.value, changes, baseline=baseline)
            )
        return RebuildSummary(
            run_ids=(run.id,),
            records=len({(record.criterion, record.category.identity) for record in batch.records}),
            changed=len({change.record_id for change in changes if change.kind is not RecordChangeKind.RETIRED}),
            retired=sum(change.kind is RecordChangeKind.RETIRED and change.releases is None for change in changes),
            with_gaps=len(
                {(record.criterion, record.category.identity) for record in batch.records if record.resolution.gaps}
            ),
            drift=len(drift),
        )

    async def list_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordGap]:
        """List titles whose current standings missing facts could change, merging their scopes' gaps."""
        session = self._session()
        statement = (
            select(TimelineCurrent.title_id, TimelineOutcome.payload["gaps"])
            .join(TimelineOutcome, TimelineOutcome.id == TimelineCurrent.outcome_id)
            .where(func.jsonb_array_length(TimelineOutcome.payload["gaps"]) > 0)
        )
        if kind is not None:
            statement = statement.join(TimelineTitle, TimelineTitle.id == TimelineCurrent.title_id).where(
                TimelineTitle.build_kind == kind
            )
        gaps: dict[int, set[tuple[int, str]]] = defaultdict(set)
        for title_id, entries in await session.execute(statement):
            gaps[title_id].update((build_id, fact) for build_id, fact in entries)
        titles = await title_definitions(session, gaps)
        return tuple(
            RecordGap(
                record_id=title_id,
                catalogue_name=definition.name_for_category(title.category.identity, title.base_title),
                criterion=RecordCriterion(title.base_title),
                build_ids=tuple(build_id for build_id, _ in sorted(gaps[title_id])),
                fields=tuple(RecordFact(fact) for _, fact in sorted(gaps[title_id])),
                build_kind=BuildKind(title.build_kind),
            )
            for title_id, (title, definition) in sorted(titles.items())
        )

    async def list_title_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordNameDiagnostic]:
        """List the latest names of titles with current standings that contain formatter diagnostics."""
        session = self._session()
        statement = (
            select(TimelineTitle.id, TimelineTitle.build_kind, RecordDefinition)
            .join(RecordDefinition, RecordDefinition.id == RecordDefinition.latest_id(TimelineTitle.id))
            .where(
                exists().where(TimelineCurrent.title_id == TimelineTitle.id),
                RecordDefinition.title_diagnostics != [],
            )
            .order_by(TimelineTitle.id)
        )
        if kind is not None:
            statement = statement.where(TimelineTitle.build_kind == kind)
        return tuple(
            RecordNameDiagnostic(
                record_id=title_id,
                title=definition.catalogue_name.inline,
                diagnostics=tuple(definition.title_diagnostics),
                build_kind=BuildKind(build_kind),
            )
            for title_id, build_kind, definition in await session.execute(statement)
        )

    async def stored_record(self, title_id: int, version: str = RecordVersionShortcut.ALL_TIME) -> StoredRecord | None:
        session = self._session()
        standing = await title_standing(session, title_id=title_id, version=version)
        if standing is None:
            return None
        category = (standing.version_id, standing.category)
        memberships = await _category_memberships(
            session, frozenset({category}), {standing.category: standing.category_id}
        )
        membership = memberships.get(category)
        return StoredRecord(
            record_id=title_id,
            catalogue_name=standing.catalogue_name,
            kind=standing.build_kind,
            criterion=standing.criterion,
            version_id=standing.version_id,
            category=standing.category,
            holder_build_ids=standing.holder_build_ids,
            gaps=standing.outcome.gaps,
            member_build_ids=tuple(membership.build_ids) if membership else (),
            frontier=standing.outcome.frontier,
        )

    async def list_published_records(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordListSort = RecordListSort.ID,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
    ) -> Page[TitleStanding]:
        """List one page of current standings in display order; ties fall back to the title ID."""
        session = self._session()
        definition = aliased(RecordDefinition)
        listing = (await self._standings(filters)).outerjoin(
            definition, definition.id == RecordDefinition.latest_id(TimelineTitle.id)
        )
        page = await _title_order(sort, definition).page(
            session, listing, selector, page_size=page_size, total=await self.count_published_records(filters=filters)
        )
        return replace(page, items=await describe_standings(session, page.items))

    async def count_published_records(self, *, filters: RecordListFilters = ALL_RECORDS) -> int:
        """Count current standings."""
        listing = (await self._current(filters)).subquery()
        return await self._session().scalar(select(func.count()).select_from(listing)) or 0

    async def list_record_categories(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
    ) -> Page[tuple[GroupedStanding, ...]]:
        """List one offset-addressed page of categories, each as its current standings in criterion order."""
        session = self._session()
        key = RecordCategory.id
        listing = (await self._current(filters)).with_only_columns(key).group_by(key)
        order = RecordCategory.catalogue_order
        if sort is RecordCategorySort.RECENTLY_CHANGED:
            order = func.max(_changed_at()).desc().nulls_last()
        offset = selector.offset or 0
        page = (
            await session.execute(
                listing.add_columns(func.count().over()).order_by(order, key).offset(offset).limit(page_size)
            )
        ).all()
        if not page:
            total = await session.scalar(select(func.count()).select_from(listing.subquery())) if offset else 0
            return offset_page((), offset=offset, page_size=page_size, total=total or 0)
        ids = [category_id for category_id, _ in page]
        total = page[0][1]
        by_id = await self._grouped(ids, filters)
        items = tuple(tuple(by_id[id_]) for id_ in ids if by_id[id_])
        return offset_page(items, offset=offset, page_size=page_size, total=total)

    async def list_record_series(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
    ) -> Page[tuple[int, tuple[GroupedStanding, ...]]]:
        """List one offset-addressed page of series, each as its ID and its categories' standings by size.

        A series is the categories that differ only in door opening or extender length, and its
        ID is its lowest category ID among the listed ones. Catalogue order puts fewer
        restrictions first, then larger series; within a series, smaller sizes come first.
        Pass one criterion in `filters`, since a series compares one measurement.
        """
        session = self._session()
        category = RecordCategory
        categories = (
            (await self._current(filters))
            .with_only_columns(
                category.id.label("category_id"),
                category.catalogue_order,
                func.cardinality(category.restriction_ids).label("restrictions"),
                func.min(category.id).over(partition_by=category.series()).label("series"),
                _changed_at().label("changed_at"),
            )
            .subquery()
        )
        series = (
            select(
                categories.c.series,
                func.min(categories.c.restrictions).label("restrictions"),
                func.count(categories.c.category_id.distinct()).label("size"),
                func.max(categories.c.changed_at).label("changed_at"),
            )
            .group_by(categories.c.series)
            .subquery()
        )
        order = (
            (series.c.restrictions, series.c.size.desc())
            if sort is RecordCategorySort.CATALOGUE
            else (series.c.changed_at.desc().nulls_last(),)
        )
        offset = selector.offset or 0
        page = (
            await session.execute(
                select(series.c.series, func.count().over())
                .order_by(*order, series.c.series)
                .offset(offset)
                .limit(page_size)
            )
        ).all()
        if not page:
            # There is no window count to read when the requested offset skips every series.
            total = await session.scalar(select(func.count()).select_from(series)) or 0
            return offset_page((), offset=offset, page_size=page_size, total=total)
        members = (
            await session.execute(
                select(categories.c.series, categories.c.category_id)
                .group_by(categories.c.series, categories.c.category_id, categories.c.catalogue_order)
                .where(categories.c.series.in_([id_ for id_, _ in page]))
                .order_by(categories.c.series, categories.c.catalogue_order)
            )
        ).all()
        by_category = await self._grouped([category_id for _, category_id in members], filters)
        by_series: dict[int, list[GroupedStanding]] = defaultdict(list)
        for series_id, category_id in members:
            by_series[series_id].extend(by_category[category_id])
        items = tuple((id_, tuple(by_series[id_])) for id_, _ in page if by_series[id_])
        return offset_page(items, offset=offset, page_size=page_size, total=page[0][1])

    async def _grouped(
        self, category_ids: Sequence[int], filters: RecordListFilters
    ) -> dict[int, list[GroupedStanding]]:
        """Load the current standings in `category_ids` that match `filters`, in criterion order."""
        session = self._session()
        listing = (await self._standings(replace(filters, door_opening=ANY_DOOR_OPENING))).where(
            TimelineCurrent.category_id.in_(category_ids)
        )
        standings = await describe_standings(session, (await session.execute(listing)).tuples().all())
        definitions = await title_definitions(session, [standing.title_id for standing in standings])
        criteria = list(RecordCriterion)
        by_id: dict[int, list[GroupedStanding]] = defaultdict(list)
        for standing in sorted(standings, key=lambda standing: criteria.index(standing.criterion)):
            _, definition = definitions[standing.title_id]
            category, criterion = standing.category, standing.criterion
            opening = category.shape.opening if isinstance(category.shape, DoorShape) else None
            by_id[standing.category_id].append(
                GroupedStanding(
                    standing,
                    definition.name_for_category(category, criterion, omit_criterion=True),
                    definition.name_for_category(category, criterion, omit_criterion=True, omit_size=True),
                    DoorOpeningSize(*opening) if opening else None,
                )
            )
        return by_id

    async def record_criteria(self, *, filters: RecordListFilters = ALL_RECORDS) -> tuple[RecordCriterion, ...]:
        """The criteria a listing could show, ignoring its criterion filter, in criterion order."""
        listing = (await self._current(replace(filters, criteria=()))).with_only_columns(TimelineCurrent.criterion)
        found = set(await self._session().scalars(listing.distinct()))
        return tuple(criterion for criterion in RecordCriterion if criterion in found)

    async def publication_marker(self) -> tuple[int | None, tuple[tuple[str, int | None], ...]]:
        """The latest publication and every alias target; every change to current rows publishes."""
        session = self._session()
        latest = await session.scalar(select(func.max(TimelinePublication.id)))
        aliases = await session.execute(
            select(RecordVersionAlias.name, RecordVersionAlias.version_id).order_by(
                RecordVersionAlias.name, RecordVersionAlias.version_id
            )
        )
        return latest, tuple(aliases.tuples())

    async def record_category_choices(self, *, filters: RecordListFilters = ALL_RECORDS) -> RecordCategoryChoices:
        """Find structural choices without joining holders to count builds."""
        session = self._session()
        broad = replace(filters, criteria=(), door_opening=ANY_DOOR_OPENING, door_orientations=())
        category = RecordCategory
        dimensions = (
            TimelineCurrent.criterion,
            category.orientation,
            category.door_width,
            category.door_height,
            category.door_depth,
        )
        sizes: dict[tuple[int, int, bool], int] = defaultdict(int)
        openings: set[tuple[int, int, int, bool]] = set()
        criteria: set[str] = set()
        orientations: set[str] = set()
        for criterion, door_type, w, h, d, frequency in await session.execute(
            (await self._current(broad)).with_only_columns(*dimensions, func.count()).group_by(*dimensions)
        ):
            known = w is not None and h is not None and d is not None
            flippable = door_type in FLIPPABLE_ORIENTATIONS
            matches_opening = filters.door_opening.is_any or (
                known and filters.door_opening.contains((w, h, d), flippable=flippable)
            )
            matches_criterion = not filters.criteria or criterion in filters.criteria
            matches_orientation = not filters.door_orientations or door_type in filters.door_orientations
            if matches_opening and matches_orientation:
                criteria.add(criterion)
            if matches_opening and matches_criterion and door_type is not None:
                orientations.add(door_type)
            if known and matches_criterion and matches_orientation:
                sizes[w, h, flippable] += frequency
                openings.add((w, h, d, flippable))

        suggestions = []
        if openings:
            for expression in suggested_openings(dict(sorted(sizes.items()))):
                predicate = DoorOpeningFilter.parse(expression)
                if any(predicate.contains((w, h, d), flippable=flippable) for w, h, d, flippable in openings):
                    suggestions.append(expression)

        return RecordCategoryChoices(
            criteria=tuple(criterion for criterion in RecordCriterion if criterion in criteria),
            openings=tuple(suggestions),
            door_orientations=tuple(door_type for door_type in DOOR_ORIENTATION_NAMES if door_type in orientations),
            **await self._tag_options(filters),
            creators=await self._creator_options(replace(filters, creator_name_ids=())),
        )

    async def _creator_options(self, filters: RecordListFilters) -> tuple[RecordFilterOption, ...]:
        """The creator names credited on the current holders matching `filters`."""
        outcomes = (await self._current(filters)).with_only_columns(TimelineCurrent.outcome_id).distinct().subquery()
        creators = (
            select(CreatorAlias.id, CreatorAlias.name)
            .select_from(outcomes)
            .join(TimelineOutcomeBuild, TimelineOutcomeBuild.outcome_id == outcomes.c.outcome_id)
            .join(BuildCredit, BuildCredit.build_id == TimelineOutcomeBuild.build_id)
            .join(CreatorAlias, CreatorAlias.id == BuildCredit.alias_id)
            .where(~TimelineOutcomeBuild.tied)
            .distinct()
            .order_by(CreatorAlias.name, CreatorAlias.id)
        )
        return tuple(RecordFilterOption(str(id_), name) for id_, name in await self._session().execute(creators))

    async def _tag_options(self, filters: RecordListFilters) -> dict[str, tuple[RecordFilterOption, ...]]:
        """The published patterns, restrictions and showcase tags the listing could be narrowed to.

        Patterns and restrictions come from the matching categories, each ignoring its own filter.
        A door category with an expansion subtype also offers the generic Expandable tag.
        Showcase tags come from current holders' builds.
        """
        session = self._session()
        pattern_filters = replace(filters, any_pattern_slugs=())
        restriction_filters = replace(filters, unrestricted=False)
        types, _, _ = found = await self._category_tags(pattern_filters)
        if restriction_filters != pattern_filters:
            found = await self._category_tags(restriction_filters)
        _, restrictions, door_restrictions = found
        outcomes = (await self._current(filters)).with_only_columns(TimelineCurrent.outcome_id).distinct().subquery()
        showcase = set(
            await session.scalars(
                select(TagAssignment.tag_id)
                .select_from(outcomes)
                .join(TimelineOutcomeBuild, TimelineOutcomeBuild.outcome_id == outcomes.c.outcome_id)
                .join(TagAssignment, TagAssignment.build_id == TimelineOutcomeBuild.build_id)
                .where(~TimelineOutcomeBuild.tied)
                .distinct()
            )
        )
        tags = (await session.scalars(select(TagDefinition).where(~TagDefinition.withdrawn))).all()
        subtypes = {tag.id for tag in tags if tag.stable_key in EXPANSION_TAGS - {EXPANDABLE}}
        if door_restrictions & subtypes:
            restrictions |= {tag.id for tag in tags if tag.stable_key == EXPANDABLE}

        def options(role: TagSemanticKind, available: set[int]) -> tuple[RecordFilterOption, ...]:
            return tuple(
                RecordFilterOption(
                    tag.slug, tag.display_name, cast(RestrictionTypeLiteral | None, tag.restriction_type)
                )
                for tag in sorted(tags, key=lambda tag: (tag.display_name, tag.id))
                if tag.id in available
                and tag.semantic_kind == role
                and tag.moderation_status == TagModerationStatus.APPROVED
            )

        return {
            "patterns": options(TagSemanticKind.PATTERN, types),
            "restrictions": options(TagSemanticKind.RESTRICTION, restrictions),
            "tags": options(TagSemanticKind.SHOWCASE, showcase),
        }

    async def _category_tags(self, filters: RecordListFilters) -> tuple[set[int], set[int], set[int]]:
        """The type IDs, restriction IDs and door restriction IDs of the categories matching `filters`."""
        types: set[int] = set()
        restrictions: set[int] = set()
        door_restrictions: set[int] = set()
        rows = (await self._current(filters)).with_only_columns(
            RecordCategory.build_kind, RecordCategory.type_ids, RecordCategory.restriction_ids
        )
        for kind, type_ids, restriction_ids in await self._session().execute(rows.distinct()):
            types.update(type_ids)
            restrictions.update(restriction_ids)
            if kind == BuildKind.DOOR:
                door_restrictions.update(restriction_ids)
        return types, restrictions, door_restrictions

    async def list_holder_changes(
        self, *, filters: RecordListFilters = ALL_RECORDS, limit: int
    ) -> tuple[RecordHolderChange, ...]:
        """Return the latest holder changes of live standings, newest first.

        A publication counts when the scope gains a holder that the title's previous publication
        did not have there, so a title's first publication in a scope is new. Lost holders and
        new measurements of the same holders are left out.
        """
        scope = await self._scope(filters)
        publication, published = TimelinePublication, TimelinePublishedOutcome
        title, release = aliased(TimelineTitle), aliased(Version)
        in_scope = (
            published.releases.is_(None)
            if scope is None
            else published.releases.contains(sql_cast(release.id, Integer))
        )
        statement = (
            select(
                publication.title_id,
                publication.published_at,
                published.outcome_id,
                func.lag(published.outcome_id)
                .over(partition_by=publication.title_id, order_by=(publication.published_at, publication.id))
                .label("previous_id"),
            )
            .join(title, title.id == publication.title_id)
            .outerjoin(release, and_(release.id.in_(scope or ()), release.edition == title.edition))
            .outerjoin(published, and_(published.publication_id == publication.id, in_scope))
        )
        changes = statement.subquery()
        outcome, previous = aliased(TimelineOutcome), aliased(TimelineOutcome)
        build_ids = literal("$.holders[*].build_id", JSONPATH)
        holder_ids = func.jsonb_path_query_array(outcome.payload, build_ids)
        previous_ids = func.coalesce(func.jsonb_path_query_array(previous.payload, build_ids), text("'[]'::jsonb"))
        listing = (
            (await self._standings(filters))
            .add_columns(changes.c.published_at, outcome.payload, previous.payload)
            .join(changes, changes.c.title_id == TimelineTitle.id)
            .join(outcome, outcome.id == changes.c.outcome_id)
            .outerjoin(previous, previous.id == changes.c.previous_id)
            .where(func.jsonb_array_length(holder_ids) > 0, not_(previous_ids.op("@>")(holder_ids)))
            .order_by(changes.c.published_at.desc(), TimelineTitle.id)
            .limit(limit)
        )
        rows = (await self._session().execute(listing)).all()
        standings = await describe_standings(self._session(), [row[:3] for row in rows])
        result: list[RecordHolderChange] = []
        for standing, (*_, published_at, payload, previous_payload) in zip(standings, rows, strict=True):
            now = StandingOutcome.from_payload(payload)
            before = StandingOutcome.from_payload(previous_payload or {})
            result.append(
                RecordHolderChange(
                    record_id=standing.title_id,
                    catalogue_name=standing.name,
                    criterion=standing.criterion,
                    build_kind=standing.build_kind,
                    edition=standing.edition,
                    published_at=published_at.to_stdlib(),
                    holder_build_ids=now.holder_build_ids,
                    previous_holder_build_ids=before.holder_build_ids,
                    metrics=holder_metrics(standing.build_kind, now.holders[0].measurement),
                    previous_metrics=holder_metrics(standing.build_kind, before.holders[0].measurement)
                    if before.holders
                    else {},
                )
            )
        return tuple(result)

    async def _scope(self, filters: RecordListFilters) -> frozenset[int] | None:
        """Resolve the filters' version keys to all-time (None) or the releases they name.

        No key means all-time. An alias names its target in every edition, and keys naming
        different scopes leave nothing to list.
        """
        keys = (filters.version,) if filters.version is not None else filters.version_scopes
        scopes: list[frozenset[int] | None] = []
        for key in dict.fromkeys(keys):
            if key == RecordVersionShortcut.ALL_TIME:
                scopes.append(None)
            elif RELEASE_KEY.fullmatch(key):
                scopes.append(frozenset({int(key)}))
            else:
                aliases = select(RecordVersionAlias.version_id).where(
                    RecordVersionAlias.name == key, RecordVersionAlias.version_id.is_not(None)
                )
                scopes.append(frozenset(cast(int, v) for v in await self._session().scalars(aliases)))
        if not scopes:
            return None
        return scopes[0] if all(scope == scopes[0] for scope in scopes) else frozenset()

    async def _standings(self, filters: RecordListFilters) -> Select[TimelineTitle, dict[str, object], Version | None]:
        """Select the current standings in the filters' scope that match them."""
        return await self._filtered(standing_rows(await self._scope(filters)), filters)

    async def _current(self, filters: RecordListFilters) -> Select[int, Version | None]:
        """Select the current rows in the filters' scope that match them, without titles or outcomes."""
        return await self._filtered(current_rows(await self._scope(filters)), filters)

    async def _filtered[S: Select[*tuple[Any, ...]]](self, statement: S, filters: RecordListFilters) -> S:
        """Apply list filters other than the scope to a statement over `current_rows`."""
        current, category = TimelineCurrent, RecordCategory
        if filters.edition is not None:
            statement = statement.where(category.edition == filters.edition)
        for build_kind in filters.build_kinds:
            statement = statement.where(category.build_kind == build_kind)
        if filters.criteria:
            statement = statement.where(current.criterion.in_(filters.criteria))
        statement = statement.where(
            *door_opening_conditions(
                filters.door_opening,
                category.door_width,
                category.door_height,
                category.door_depth,
                flippable=category.orientation.in_(FLIPPABLE_ORIENTATIONS),
            )
        )
        for status in filters.statuses:
            has_gaps = (
                select(TimelineOutcome.id)
                .where(
                    TimelineOutcome.id == current.outcome_id,
                    func.coalesce(func.jsonb_array_length(TimelineOutcome.payload["gaps"]), 0) > 0,
                )
                .correlate(current)
                .exists()
            )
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
            select(TagDefinition.id)
            .where(
                TagDefinition.id == any_(category.restriction_ids),
                TagDefinition.stable_key.in_(EXPANSION_TAGS - {EXPANDABLE}),
                ~TagDefinition.withdrawn,
            )
            .correlate(category)
            .exists()
        )
        for tag_id in dict.fromkeys(tag_ids):
            matches = category.has_tag(tag_id)
            if not filters.exact_tags:
                generic_expansion = (
                    select(TagDefinition.id)
                    .where(TagDefinition.id == tag_id, TagDefinition.stable_key == EXPANDABLE, ~TagDefinition.withdrawn)
                    .exists()
                )
                matches = or_(
                    matches, and_(category.build_kind == BuildKind.DOOR, generic_expansion, has_expansion_subtype)
                )
            statement = statement.where(matches)
        if filters.any_pattern_slugs:
            patterns = await self._tag_kinds((), filters.any_pattern_slugs, partial=True) or {}
            statement = statement.where(or_(false(), *(category.has_tag(id_) for id_ in patterns)))
            tag_ids.extend(patterns)
        if filters.exact_tags:
            statement = statement.where(category.only_tags(tag_ids))
        if filters.unrestricted:
            statement = statement.where(func.cardinality(category.restriction_ids) == 0)
        for creator_name_id in filters.creator_name_ids:
            statement = statement.where(
                select(TimelineOutcomeBuild.build_id)
                .join(BuildCredit, BuildCredit.build_id == TimelineOutcomeBuild.build_id)
                .where(
                    TimelineOutcomeBuild.outcome_id == current.outcome_id,
                    ~TimelineOutcomeBuild.tied,
                    BuildCredit.alias_id == creator_name_id,
                )
                .correlate(current)
                .exists()
            )
        if filters.door_orientations:
            statement = statement.where(category.orientation.in_(filters.door_orientations))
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

    async def list_requested_categories(self, kind: BuildKind) -> Sequence[CategoryIdentity]:
        """Return exact categories previously accepted through public lookup."""
        categories = await self._session().scalars(
            select(RecordCategory)
            .join(TimelineTitle, TimelineTitle.category_id == RecordCategory.id)
            .join(RecordDefinition, RecordDefinition.record_id == TimelineTitle.id)
            .where(
                TimelineTitle.build_kind == kind,
                RecordDefinition.materialization_source == MaterializationSource.PUBLIC_LOOKUP,
            )
            .distinct()
        )
        return tuple(category.identity for category in categories)

    async def save_requested_category(
        self,
        rules_revision_id: int,
        category: CategoryIdentity,
        titles: Mapping[RecordCriterion, FormattedTitle],
    ) -> int:
        """Persist an accepted category's titles and queue them; return how many titles it has."""
        session = self._session()
        ids = await category_ids(session, category.kind, [category])
        definitions = await self._write_definitions(
            session,
            rules_revision_id=rules_revision_id,
            kind=category.kind,
            writes=[
                _DefinitionWrite(criterion, category, ids[category], title, MaterializationSource.PUBLIC_LOOKUP)
                for criterion, title in titles.items()
            ],
        )
        # One title's item recomputes every criterion of its category in every scope.
        if definitions:
            title_id = min(definition.record_id for definition in definitions.values())
            await _enqueue(session, category.kind, RecomputeTarget.RECORD, "requested_category", record_id=title_id)
        return len(definitions)

    async def request_record_recompute(self, record_id: int) -> bool:
        session = self._session()
        kind = await session.scalar(select(TimelineTitle.build_kind).where(TimelineTitle.id == record_id))
        if kind is None:
            return False
        await _enqueue(session, BuildKind(kind), RecomputeTarget.RECORD, "requested", record_id=record_id)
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
                    version_id=row.version_id,
                    catalogue_name=definition.catalogue_name if definition else None,
                    run_id=row.run_id,
                    detected_at=row.detected_at.to_stdlib(),
                    published=row.published,
                    computed=row.computed,
                )
                for row, definition in page.items
            ),
        )

    async def _write_definitions(
        self,
        session: AsyncSession,
        *,
        rules_revision_id: int,
        kind: BuildKind,
        writes: Sequence[_DefinitionWrite],
    ) -> dict[tuple[RecordCriterion, int], RecordDefinition]:
        """Persist titles' wording in bulk, creating missing titles and keeping explicit public requests."""
        if not writes:
            return {}
        # Sort conflict keys consistently so concurrent lookups acquire row locks in the same order.
        ordered = sorted({write.key: write for write in writes}.values(), key=lambda write: write.key)
        # RETURNING enables SQLAlchemy's paged insertmanyvalues path instead of one statement
        # per row. Passing parameter rows separately keeps large catalogues below bind limits.
        await session.execute(
            insert(TimelineTitle)
            .on_conflict_do_nothing(constraint="record_timeline_titles_identity")
            .returning(TimelineTitle.id),
            [
                {
                    "build_kind": kind,
                    "edition": write.category.edition,
                    "category_id": write.category_id,
                    "base_title": write.criterion,
                    "fingerprint": b"",
                }
                for write in ordered
            ],
        )
        titles = await session.execute(
            select(TimelineTitle.base_title, TimelineTitle.category_id, TimelineTitle.id).where(
                TimelineTitle.base_title.in_({write.criterion for write in ordered}),
                TimelineTitle.category_id
                == any_(literal(sorted({write.category_id for write in ordered}), type_=ARRAY(BigInteger))),
            )
        )
        title_ids = {(RecordCriterion(criterion), key): id_ for criterion, key, id_ in titles}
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
            [write.values(rules_revision_id, title_ids[write.key]) for write in ordered],
            execution_options={"render_nulls": True},
        )
        by_title = {row.record_id: row for row in definitions}
        by_key = {key: by_title[title_id] for key, title_id in title_ids.items() if title_id in by_title}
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
        return by_key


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


def _holder_has_tag(tag_id: int) -> ColumnElement[bool]:
    """Whether a holder's build of the correlated current standing carries `tag_id` or a subtype of it."""
    return (
        select(TimelineOutcomeBuild.build_id)
        .join(TagAssignment, TagAssignment.build_id == TimelineOutcomeBuild.build_id)
        .where(
            TimelineOutcomeBuild.outcome_id == TimelineCurrent.outcome_id,
            ~TimelineOutcomeBuild.tied,
            TagAssignment.tag_id.in_(
                TagRelation.subtype_ids(select(TagDefinition.id).where(TagDefinition.id == tag_id))
            ),
        )
        .correlate(TimelineCurrent)
        .exists()
    )


def _changed_at() -> ScalarSelect[Instant]:
    """When Squid last published a change to the correlated current row's title."""
    return (
        select(func.max(TimelinePublication.published_at))
        .where(TimelinePublication.title_id == TimelineCurrent.title_id)
        .correlate(TimelineCurrent)
        .scalar_subquery()
    )


def _title_order(sort: RecordListSort, definition: type[RecordDefinition]) -> KeysetOrder:
    """Return the keyset order a standing listing displays in, given the titles' latest definition."""
    match sort:
        case RecordListSort.CATEGORY:
            key = RecordCategory.catalogue_order + func.lower(definition.inline_name)
            return KeysetOrder(sort, key, TimelineTitle.id, descending=False)
        case RecordListSort.ID:
            return KeysetOrder(sort, TimelineTitle.id, TimelineTitle.id, descending=True)
        case RecordListSort.RECENTLY_CHANGED:
            return KeysetOrder(sort, _changed_at(), TimelineTitle.id, descending=True)
        case RecordListSort.TITLE:
            title = func.lower(definition.inline_name, type_=String)
            return KeysetOrder(sort, title, TimelineTitle.id, descending=False)


async def _category_memberships(
    session: AsyncSession, categories: frozenset[ScopedCategory], ids: Mapping[CategoryIdentity, int]
) -> dict[ScopedCategory, RecordCategoryMembership]:
    model = RecordCategoryMembership
    by_id = {id_: category for category, id_ in ids.items()}
    by_version: dict[int | None, list[int]] = defaultdict(list)
    for version_id, category in categories:
        by_version[version_id].append(ids[category])
    populations = {}
    for version_id, wanted in by_version.items():
        for chunk in batched(wanted, _CATEGORY_FILTER_LIMIT, strict=False):
            rows = await session.scalars(
                select(model).where(model.version_id.is_not_distinct_from(version_id), model.category_id.in_(chunk))
            )
            populations.update(((row.version_id, by_id[row.category_id]), row) for row in rows)
    return populations


async def _published_standings(
    session: AsyncSession, categories: frozenset[ScopedCategory], ids: Mapping[CategoryIdentity, int]
) -> dict[tuple[int | None, CategoryIdentity, RecordCriterion], tuple[int, StandingOutcome]]:
    """Read the title and current outcome of each criterion in `categories`' scopes."""
    by_id = {id_: category for category, id_ in ids.items()}
    scopes: dict[int, set[int | None]] = defaultdict(set)
    for version_id, category in categories:
        scopes[ids[category]].add(version_id)
    standings: dict[tuple[int | None, CategoryIdentity, RecordCriterion], tuple[int, StandingOutcome]] = {}
    for chunk in batched(sorted(scopes), _CATEGORY_FILTER_LIMIT, strict=False):
        rows = await session.execute(
            select(
                TimelineTitle.id,
                TimelineTitle.category_id,
                TimelineTitle.base_title,
                TimelineCurrent.releases,
                TimelineOutcome.payload,
            )
            .join(TimelineCurrent, TimelineCurrent.title_id == TimelineTitle.id)
            .join(TimelineOutcome, TimelineOutcome.id == TimelineCurrent.outcome_id)
            .where(TimelineTitle.category_id.in_(chunk))
        )
        for title_id, category_id, criterion, releases, payload in rows:
            covered: set[int | None] = {None} if releases is None else set(release_ids(releases))
            for version_id in scopes[category_id] & covered:
                standings[version_id, by_id[category_id], RecordCriterion(criterion)] = (
                    title_id,
                    StandingOutcome.from_payload(payload),
                )
    return standings


def _drift_facts(
    holder_ids: Sequence[int],
    gaps: Sequence[CandidateGap],
    members: frozenset[int],
    frontier: FrontierResolution | None = None,
) -> dict[str, object]:
    return {
        "holder_build_ids": list(holder_ids),
        "gaps": sorted(
            ({"build_id": gap.build_id, "field": gap.field.value} for gap in gaps), key=itemgetter("build_id", "field")
        ),
        "member_build_ids": sorted(members),
        **({"frontier_points": [asdict(point) for point in frontier.points]} if frontier else {}),
    }
