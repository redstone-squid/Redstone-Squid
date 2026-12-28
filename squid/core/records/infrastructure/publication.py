"""Publish computed record batches and the categories staff request."""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from itertools import batched
from operator import itemgetter

from sqlalchemy import BigInteger, ColumnElement, any_, case, exists, func, literal, select, union, update
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import SQLColumnExpression
from whenever import Instant

from squid.core.errors import ServiceUnavailableError
from squid.core.events.infrastructure.repository import publish_domain_event
from squid.core.records.application.computation.batch import ComputationBatch, RebuildSummary
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.snapshots import PriorPublication
from squid.core.records.application.results import RecordOutcome
from squid.core.records.domain import BuildKind, CandidateGap, FormattedTitle, RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, ScopedCategory
from squid.core.records.domain.events import RecordChangeKind, RecordRunPublished
from squid.core.records.domain.frontier import FrontierResolution
from squid.core.records.domain.models import RecomputeTarget
from squid.core.records.infrastructure.categories import category_ids
from squid.core.records.infrastructure.doors.region_publications import PostgresDoorRegionPublisher
from squid.core.records.infrastructure.queue import PostgresRecordQueue
from squid.core.records.infrastructure.reads import release_ids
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
from squid.core.records.timeline_models import RecordCategory, TimelineCurrent, TimelineOutcome, TimelineTitle
from squid.core.versions.models import Version

_CATEGORY_FILTER_LIMIT = 1000
"""The most categories or records one query names as bound parameters."""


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


class PostgresRecordPublication:
    """Stage a computed batch's titles, results and memberships in the caller's transaction."""

    def __init__(
        self,
        active_session: Callable[[], AsyncSession],
        queue: PostgresRecordQueue,
        regions: PostgresDoorRegionPublisher,
    ) -> None:
        self._active_session = active_session
        self._queue = queue
        self.regions = regions

    async def catalogue_releases(self, kind: BuildKind) -> dict[int, str]:
        """Return the releases whose category members are kept: alias targets, current or former."""
        targets = union(
            select(RecordVersionAlias.version_id).where(RecordVersionAlias.version_id.is_not(None)),
            select(RecordCategoryMembership.version_id).where(
                RecordCategoryMembership.build_kind == kind, RecordCategoryMembership.version_id.is_not(None)
            ),
        ).subquery()
        releases = await self._active_session().scalars(
            select(Version).join(targets, targets.c.version_id == Version.id).order_by(Version.id)
        )
        return {release.id: release.name for release in releases}

    async def input_generation(self, kind: BuildKind) -> int:
        return (
            await self._active_session().execute(
                select(RecordInputGeneration.generation).where(RecordInputGeneration.build_kind == kind)
            )
        ).scalar_one()

    async def prior_publication(self, kind: BuildKind, build_ids: frozenset[int]) -> PriorPublication:
        """Read the kind's live categories and the live categories `build_ids` belong to.

        A category is live in a catalogue scope while one of its titles has a current result there.
        """
        session = self._active_session()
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

    async def record_categories(self, record_ids: frozenset[int]) -> frozenset[ScopedCategory]:
        if not record_ids:
            return frozenset()
        categories = await self._active_session().scalars(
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
        results become one `RecordRunPublished` event.
        """
        session = self._active_session()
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
        await session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"record-publish:{batch.kind.value}", 0)))
        )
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
            session, batch.kind, {*affected, *(record.category.identity for record in batch.titles)}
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
                for record in batch.titles
                if record.category.identity not in newer
            ],
        )
        memberships = await category_memberships(session, categories, ids)
        members: dict[ScopedCategory, frozenset[int]] = dict.fromkeys(categories, frozenset())
        for record in records:
            members[record.version_id, record.category.identity] = frozenset(
                candidate.build_id for candidate in record.category.candidates
            )
        drift: list[RecordDriftRow] = []
        if batch.expected_changes is not None:
            unexpected = categories - batch.expected_changes
            published = await _published_results(session, unexpected, ids)
            computed = {
                (record.version_id, record.category.identity, record.criterion): record
                for record in records
                if (record.version_id, record.category.identity) in unexpected
            }
            for scope in published.keys() | computed.keys():
                version_id, key, criterion = scope
                result = published.get(scope)
                record = computed.get(scope)
                title_id = result[0] if result is not None else definitions[criterion, ids[key]].record_id
                old: dict[str, object] = {}
                new: dict[str, object] = {}
                if result is not None:
                    outcome = result[1]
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

    async def list_requested_categories(self, kind: BuildKind) -> Sequence[CategoryIdentity]:
        """Return exact categories previously accepted through public lookup."""
        categories = await self._active_session().scalars(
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
    ) -> dict[RecordCriterion, int]:
        """Persist an accepted category's titles and queue them; return their IDs."""
        session = self._active_session()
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
            await self._queue.enqueue(category.kind, RecomputeTarget.RECORD, "requested_category", record_id=title_id)
        return {criterion: definition.record_id for (criterion, _), definition in definitions.items()}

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


def _id_in(column: SQLColumnExpression[int], ids: Iterable[int]) -> ColumnElement[bool]:
    """Bind a catalogue-sized set of IDs as one parameter."""
    return column == any_(literal(list(ids), type_=ARRAY(BigInteger)))


async def category_memberships(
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


async def _published_results(
    session: AsyncSession, categories: frozenset[ScopedCategory], ids: Mapping[CategoryIdentity, int]
) -> dict[tuple[int | None, CategoryIdentity, RecordCriterion], tuple[int, RecordOutcome]]:
    """Read the title and current outcome of each criterion in `categories`' scopes."""
    by_id = {id_: category for category, id_ in ids.items()}
    scopes: dict[int, set[int | None]] = defaultdict(set)
    for version_id, category in categories:
        scopes[ids[category]].add(version_id)
    results: dict[tuple[int | None, CategoryIdentity, RecordCriterion], tuple[int, RecordOutcome]] = {}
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
                results[version_id, by_id[category_id], RecordCriterion(criterion)] = (
                    title_id,
                    RecordOutcome.from_payload(payload),
                )
    return results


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
