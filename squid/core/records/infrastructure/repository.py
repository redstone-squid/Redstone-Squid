"""PostgreSQL record publication, queries, and recompute queue."""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from itertools import batched
from operator import itemgetter
from re import fullmatch
from typing import Any, cast, get_args

from pydantic import TypeAdapter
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
    true,
    union,
    update,
)
from sqlalchemy import (
    cast as sql_cast,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, JSONPATH, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import SQLColumnExpression
from sqlalchemy.sql.selectable import CTE, CompoundSelect, ScalarSelect
from whenever import Instant

from squid.core.accounts.models import CreatorAlias
from squid.core.builds.domain import (
    ANY_DOOR_OPENING,
    DOOR_ORIENTATION_NAMES,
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
from squid.core.records.application.metrics import holder_metrics
from squid.core.records.application.models import (
    ALL_RECORDS,
    ChoiceCount,
    ComputationBatch,
    CreatorCount,
    DoorOpeningSize,
    GroupedStanding,
    PriorPublication,
    RebuildSummary,
    RecomputeItem,
    RecordCategoryChoices,
    RecordCategorySort,
    RecordCriterionTab,
    RecordDrift,
    RecordEditionReleases,
    RecordGap,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
    RecordNameDiagnostic,
    RecordReleaseAlias,
    RecordStatus,
    ReleaseRun,
    ScopedCategory,
    StandingOutcome,
    TagCount,
    TitleStanding,
)
from squid.core.records.application.ports import RecomputeLease, StoredRecord
from squid.core.records.domain import (
    BuildKind,
    CandidateGap,
    FormattedTitle,
    RecordCriterion,
    RecordFact,
    RecordVersionShortcut,
)
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.events import RecordChangeKind, RecordRunPublished
from squid.core.records.domain.frontier import FrontierResolution
from squid.core.records.domain.models import RELEASE_KEY, RecomputeTarget, RecordRelease
from squid.core.records.infrastructure.catalogue_order import (
    category_door_orientation,
    category_opening_flippable,
    category_order_key,
    category_restriction_count,
    category_series,
    door_opening_axes,
)
from squid.core.records.infrastructure.doors.region_publications import PostgresDoorRecordRegions
from squid.core.records.infrastructure.release_timelines import (
    describe_standings,
    release_ids,
    release_runs,
    replace_release_timelines,
    standing_rows,
    title_criteria,
    title_definitions,
    title_standing,
)
from squid.core.records.models import (
    ComputationRun,
    MaterializationSource,
    RecordCategoryMembership,
    RecordChoiceCache,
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
    TimelineCurrent,
    TimelineOutcome,
    TimelineOutcomeBuild,
    TimelinePublication,
    TimelinePublishedOutcome,
    TimelineTitle,
)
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
        for key, ranges in await session.execute(
            select(TimelineTitle.category_key, TimelineCurrent.releases)
            .join(TimelineCurrent, TimelineCurrent.title_id == TimelineTitle.id)
            .where(TimelineTitle.build_kind == kind)
            .distinct()
        ):
            if ranges is None:
                live.add((None, key))
            else:
                live.update((id_, key) for id_ in release_ids(ranges) if id_ in releases)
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
        keys = await self._session().scalars(
            select(TimelineTitle.category_key).where(_id_in(TimelineTitle.id, record_ids))
        )
        return frozenset((None, key) for key in keys)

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

        keys = None if batch.full else {key for _, key in batch.affected_categories}
        newer_titles = select(TimelineTitle.category_key).where(
            TimelineTitle.build_kind == batch.kind, TimelineTitle.input_generation > batch.input_generation
        )
        if keys is not None:
            newer_titles = newer_titles.where(
                TimelineTitle.category_key == any_(literal(sorted(keys), type_=ARRAY(String)))
            )
        newer = set(await session.scalars(newer_titles.distinct()))
        categories = frozenset(category for category in batch.affected_categories if category[1] not in newer)
        records = tuple(record for record in batch.records if record.category.identity.key not in newer)
        definitions = await self._write_definitions(
            session,
            rules_revision_id=batch.rules_revision_id,
            kind=batch.kind,
            writes=[
                _DefinitionWrite(
                    record.criterion,
                    record.category.identity.key,
                    record.title,
                    MaterializationSource(record.category.source),
                    tuple((RecordTagRole.RESTRICTION, tag_id) for tag_id in record.category.identity.restriction_ids),
                )
                for record in records
            ],
        )
        memberships = await _category_memberships(session, batch.kind, categories)
        members: dict[ScopedCategory, frozenset[int]] = dict.fromkeys(categories, frozenset())
        for record in records:
            members[record.version_id, record.category.identity.key] = frozenset(
                candidate.build_id for candidate in record.category.candidates
            )
        drift: list[RecordDriftRow] = []
        if batch.expected_changes is not None:
            unexpected = categories - batch.expected_changes
            published = await _published_standings(session, batch.kind, unexpected)
            computed = {
                (record.version_id, record.category.identity.key, record.criterion): record
                for record in records
                if (record.version_id, record.category.identity.key) in unexpected
            }
            for scope in published.keys() | computed.keys():
                version_id, key, criterion = scope
                standing = published.get(scope)
                record = computed.get(scope)
                title_id = standing[0] if standing is not None else definitions[criterion, key].record_id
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
                            build_kind=batch.kind, version_id=version_id, category_key=key, build_ids=sorted(build_ids)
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
            keys,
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
            records=len({(record.criterion, record.category.identity.key) for record in batch.records}),
            changed=len({change.record_id for change in changes if change.kind is not RecordChangeKind.RETIRED}),
            retired=sum(change.kind is RecordChangeKind.RETIRED and change.releases is None for change in changes),
            with_gaps=len(
                {(record.criterion, record.category.identity.key) for record in batch.records if record.resolution.gaps}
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
                catalogue_name=definition.name_for_category(title.category_key, title.base_title),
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
        category = (standing.version_id, standing.category_key)
        memberships = await _category_memberships(session, standing.build_kind, frozenset({category}))
        membership = memberships.get(category)
        return StoredRecord(
            record_id=title_id,
            catalogue_name=standing.catalogue_name,
            kind=standing.build_kind,
            criterion=standing.criterion,
            version_id=standing.version_id,
            category_key=standing.category_key,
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
        listing = (await self._standings(filters)).subquery()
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
        matching = (
            (await self._standings(filters))
            .with_only_columns(TimelineTitle.category_key, _changed_at().label("changed_at"))
            .subquery()
        )
        categories = (
            select(matching.c.category_key, func.max(matching.c.changed_at).label("changed_at"))
            .group_by(matching.c.category_key)
            .subquery()
        )
        total = await session.scalar(select(func.count()).select_from(categories)) or 0
        order = (
            category_order_key(categories.c.category_key)
            if sort is RecordCategorySort.CATALOGUE
            else categories.c.changed_at.desc().nulls_last()
        )
        offset = selector.offset or 0
        keys = (
            await session.scalars(
                select(categories.c.category_key)
                .order_by(order, categories.c.category_key)
                .offset(offset)
                .limit(page_size)
            )
        ).all()
        by_key = await self._grouped(keys, filters)
        items = tuple(tuple(by_key[key]) for key in keys if by_key[key])
        return offset_page(items, offset=offset, page_size=page_size, total=total)

    async def list_record_series(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
    ) -> Page[tuple[str, tuple[GroupedStanding, ...]]]:
        """List one offset-addressed page of series, each as its key and its categories' standings by size.

        A series is the categories that differ only in door opening or extender length. Catalogue
        order puts fewer restrictions first, then larger series; within a series, smaller sizes
        come first. Pass one criterion in `filters`, since a series compares one measurement.
        """
        session = self._session()
        key = TimelineTitle.category_key
        categories = (
            (await self._standings(filters))
            .with_only_columns(key, category_series(key).label("series"), _changed_at().label("changed_at"))
            .subquery()
        )
        series = (
            select(
                categories.c.series,
                func.min(category_restriction_count(categories.c.category_key)).label("restrictions"),
                func.count(categories.c.category_key.distinct()).label("size"),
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
                select(categories.c.series, categories.c.category_key)
                .group_by(categories.c.series, categories.c.category_key)
                .where(categories.c.series.in_([key for key, _ in page]))
                .order_by(categories.c.series, category_order_key(categories.c.category_key))
            )
        ).all()
        by_key = await self._grouped([category for _, category in members], filters)
        by_series: dict[str, list[GroupedStanding]] = defaultdict(list)
        for key_, category in members:
            by_series[key_].extend(by_key[category])
        items = tuple((key_, tuple(by_series[key_])) for key_, _ in page if by_series[key_])
        return offset_page(items, offset=offset, page_size=page_size, total=page[0][1])

    async def _grouped(
        self, category_keys: Sequence[str], filters: RecordListFilters
    ) -> dict[str, list[GroupedStanding]]:
        """Load the current standings in `category_keys` that match `filters`, in criterion order."""
        session = self._session()
        listing = (await self._standings(replace(filters, door_opening=ANY_DOOR_OPENING))).where(
            TimelineTitle.category_key.in_(category_keys)
        )
        rows = (await session.execute(listing.add_columns(*door_opening_axes(TimelineTitle.category_key)))).all()
        openings = {
            title.id: DoorOpeningSize(width, height, depth)
            if width is not None and height is not None and depth is not None
            else None
            for title, _, _, width, height, depth in rows
        }
        standings = await describe_standings(
            session, [(title, payload, release) for title, payload, release, *_ in rows]
        )
        definitions = await title_definitions(session, openings.keys())
        criteria = list(RecordCriterion)
        by_key: dict[str, list[GroupedStanding]] = defaultdict(list)
        for standing in sorted(standings, key=lambda standing: criteria.index(standing.criterion)):
            _, definition = definitions[standing.title_id]
            key, criterion = standing.category_key, standing.criterion
            by_key[key].append(
                GroupedStanding(
                    standing,
                    definition.name_for_category(key, criterion, omit_criterion=True),
                    definition.name_for_category(key, criterion, omit_criterion=True, omit_size=True),
                    openings[standing.title_id],
                )
            )
        return by_key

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
        """Join standings to their holders once and mark which structural filters each row matches."""
        title = TimelineTitle
        holder = aliased(TimelineOutcomeBuild)
        width, height, depth = door_opening_axes(title.category_key)
        broad = replace(filters, build_kinds=(), criteria=(), door_opening=ANY_DOOR_OPENING, door_orientations=())
        statement = (
            (await self._standings(broad))
            .with_only_columns(
                title.id.label("record_id"),
                title.base_title.label("criterion"),
                title.category_key,
                title.build_kind,
                width.label("door_width"),
                height.label("door_height"),
                depth.label("door_depth"),
                and_(true(), *(title.build_kind == kind for kind in filters.build_kinds)).label("matches_kind"),
                and_(true(), *(title.base_title == criterion for criterion in filters.criteria)).label(
                    "matches_criterion"
                ),
                and_(
                    true(),
                    *door_opening_conditions(
                        filters.door_opening,
                        width,
                        height,
                        depth,
                        flippable=category_opening_flippable(title.category_key),
                    ),
                ).label("matches_opening"),
                (
                    category_door_orientation(title.category_key).in_(filters.door_orientations)
                    if filters.door_orientations
                    else true()
                ).label("matches_orientation"),
                holder.build_id,
            )
            .outerjoin(holder, and_(holder.outcome_id == TimelineCurrent.outcome_id, ~holder.tied))
        )
        return statement.cte()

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

    async def _filtered[S: Select[*tuple[Any, ...]]](self, statement: S, filters: RecordListFilters) -> S:
        """Apply list filters other than the scope to a statement over `standing_rows`."""
        title = TimelineTitle
        definition_id = RecordDefinition.latest_id(title.id)
        if filters.edition is not None:
            statement = statement.where(title.edition == filters.edition)
        for build_kind in filters.build_kinds:
            statement = statement.where(title.build_kind == build_kind)
        for criterion in filters.criteria:
            statement = statement.where(title.base_title == criterion)
        statement = statement.where(
            *door_opening_conditions(
                filters.door_opening,
                *door_opening_axes(title.category_key),
                flippable=category_opening_flippable(title.category_key),
            )
        )
        for status in filters.statuses:
            has_gaps = func.coalesce(func.jsonb_array_length(TimelineOutcome.payload["gaps"]), 0) > 0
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
                RecordDefinitionTag.definition_id == definition_id,
                TagDefinition.stable_key.in_(EXPANSION_TAGS - {EXPANDABLE}),
                ~TagDefinition.withdrawn,
            )
            .exists()
        )
        for tag_id in dict.fromkeys(tag_ids):
            matches = RecordDefinitionTag.matches(definition_id, title.category_key, tag_id)
            if not filters.exact_tags:
                generic_expansion = (
                    select(TagDefinition.id)
                    .where(TagDefinition.id == tag_id, TagDefinition.stable_key == EXPANDABLE, ~TagDefinition.withdrawn)
                    .exists()
                )
                matches = or_(
                    matches, and_(title.build_kind == BuildKind.DOOR, generic_expansion, has_expansion_subtype)
                )
            statement = statement.where(matches)
        if filters.any_pattern_slugs:
            patterns = await self._tag_kinds((), filters.any_pattern_slugs, partial=True) or {}
            statement = statement.where(
                or_(false(), *(RecordDefinitionTag.matches(definition_id, title.category_key, id_) for id_ in patterns))
            )
            tag_ids.extend(patterns)
        if filters.exact_tags:
            statement = statement.where(RecordDefinitionTag.only(definition_id, title.category_key, tag_ids))
        if filters.unrestricted:
            statement = statement.where(
                ~select(RecordDefinitionTag.tag_id).where(RecordDefinitionTag.definition_id == definition_id).exists()
            )
        for creator_name_id in filters.creator_name_ids:
            statement = statement.where(
                select(TimelineOutcomeBuild.build_id)
                .join(BuildCredit, BuildCredit.build_id == TimelineOutcomeBuild.build_id)
                .where(
                    TimelineOutcomeBuild.outcome_id == TimelineCurrent.outcome_id,
                    ~TimelineOutcomeBuild.tied,
                    BuildCredit.alias_id == creator_name_id,
                )
                .correlate(TimelineCurrent)
                .exists()
            )
        if filters.door_orientations:
            statement = statement.where(category_door_orientation(title.category_key).in_(filters.door_orientations))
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
        keys = await self._session().scalars(
            select(TimelineTitle.category_key)
            .join(RecordDefinition, RecordDefinition.record_id == TimelineTitle.id)
            .where(
                TimelineTitle.build_kind == kind,
                RecordDefinition.materialization_source == MaterializationSource.PUBLIC_LOOKUP,
            )
            .distinct()
        )
        return tuple(identity for key in keys if (identity := CategoryIdentity.from_key(key)) is not None)

    async def save_requested_category(
        self,
        rules_revision_id: int,
        category: CategoryIdentity,
        titles: Mapping[RecordCriterion, FormattedTitle],
    ) -> int:
        """Persist an accepted category's titles and queue them; return how many titles it has."""
        session = self._session()
        definitions = await self._write_definitions(
            session,
            rules_revision_id=rules_revision_id,
            kind=category.kind,
            writes=[
                _DefinitionWrite(
                    criterion,
                    category.key,
                    title,
                    MaterializationSource.PUBLIC_LOOKUP,
                    tuple((RecordTagRole.RESTRICTION, tag_id) for tag_id in category.restriction_ids),
                )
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
    ) -> dict[tuple[RecordCriterion, str], RecordDefinition]:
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
                    "edition": CategoryIdentity.edition_from_key(write.category_key),
                    "category_key": write.category_key,
                    "base_title": write.criterion,
                    "fingerprint": b"",
                }
                for write in ordered
            ],
        )
        titles = await session.execute(
            select(TimelineTitle.base_title, TimelineTitle.category_key, TimelineTitle.id).where(
                TimelineTitle.build_kind == kind,
                TimelineTitle.base_title.in_({write.criterion for write in ordered}),
                TimelineTitle.category_key
                == any_(literal(sorted({write.category_key for write in ordered}), type_=ARRAY(String))),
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
    """When Squid last published a change to the correlated title."""
    return (
        select(func.max(TimelinePublication.published_at))
        .where(TimelinePublication.title_id == TimelineTitle.id)
        .correlate(TimelineTitle)
        .scalar_subquery()
    )


def _only_all_time(filters: RecordListFilters) -> bool:
    if filters.version is not None:
        return filters.version == "all_time"
    return bool(filters.version_scopes) and all(key == "all_time" for key in filters.version_scopes)


def _title_order(sort: RecordListSort, definition: type[RecordDefinition]) -> KeysetOrder:
    """Return the keyset order a standing listing displays in, given the titles' latest definition."""
    match sort:
        case RecordListSort.CATEGORY:
            key = category_order_key(TimelineTitle.category_key.expression) + func.lower(definition.inline_name)
            return KeysetOrder(sort, key, TimelineTitle.id, descending=False)
        case RecordListSort.ID:
            return KeysetOrder(sort, TimelineTitle.id, TimelineTitle.id, descending=True)
        case RecordListSort.RECENTLY_CHANGED:
            return KeysetOrder(sort, _changed_at(), TimelineTitle.id, descending=True)
        case RecordListSort.TITLE:
            title = func.lower(definition.inline_name, type_=String)
            return KeysetOrder(sort, title, TimelineTitle.id, descending=False)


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


async def _published_standings(
    session: AsyncSession, kind: BuildKind, categories: frozenset[ScopedCategory]
) -> dict[tuple[int | None, str, RecordCriterion], tuple[int, StandingOutcome]]:
    """Read the title and current outcome of each criterion in `categories`' scopes."""
    scopes: dict[str, set[int | None]] = defaultdict(set)
    for version_id, key in categories:
        scopes[key].add(version_id)
    standings: dict[tuple[int | None, str, RecordCriterion], tuple[int, StandingOutcome]] = {}
    for chunk in batched(sorted(scopes), _CATEGORY_FILTER_LIMIT, strict=False):
        rows = await session.execute(
            select(
                TimelineTitle.id,
                TimelineTitle.category_key,
                TimelineTitle.base_title,
                TimelineCurrent.releases,
                TimelineOutcome.payload,
            )
            .join(TimelineCurrent, TimelineCurrent.title_id == TimelineTitle.id)
            .join(TimelineOutcome, TimelineOutcome.id == TimelineCurrent.outcome_id)
            .where(TimelineTitle.build_kind == kind, TimelineTitle.category_key.in_(chunk))
        )
        for title_id, key, criterion, releases, payload in rows:
            covered: set[int | None] = {None} if releases is None else set(release_ids(releases))
            for version_id in scopes[key] & covered:
                standings[version_id, key, RecordCriterion(criterion)] = (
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
