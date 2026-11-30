"""Record computation orchestration."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import UTC, datetime

import anyio

from squid.core.actors import ActingContext, application_operation
from squid.core.catalogue.domain import TitleTag
from squid.core.catalogue.domain.titles import TitleSection, TitleToken
from squid.core.errors import DataIntegrityError, InvalidStateError
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import RECORD_ENTRY_INSPECT, RECORD_ENTRY_REBUILD
from squid.core.records.application.affected import ScopeCategories, Threshold
from squid.core.records.application.competition import compute_door_competitions
from squid.core.records.application.door_categories import door_category_lookup, family_at_category
from squid.core.records.application.expansion_regions import DoorRangeQuery
from squid.core.records.application.frontier import compute_frontier_record
from squid.core.records.application.history import DoorHolderHistory, reconstruct_history
from squid.core.records.application.live import (
    LiveDoorRecord,
    evaluate_door_record,
    resolve_door_configurations,
)
from squid.core.records.application.models import (
    ALL_RECORDS,
    CandidateBuild,
    CandidateTag,
    CategoryCandidates,
    ComputationBatch,
    ComputedRecordResult,
    PublicRecordDetail,
    PublicRecordSummary,
    PublishedRecordResult,
    QueueProcessSummary,
    RebuildSummary,
    RecomputeItem,
    RecomputeTarget,
    RecordCategoryChoices,
    RecordCategorySort,
    RecordCategorySummary,
    RecordDrift,
    RecordGap,
    RecordHolderChange,
    RecordInspection,
    RecordListFilters,
    RecordListSort,
    RecordLookupRequest,
    RecordNameDiagnostic,
    ScopedCategory,
)
from squid.core.records.application.ports import (
    PublicRecordUnitOfWork,
    RecomputeLease,
    RecordBuildReader,
    RecordUnitOfWork,
    StoredRecord,
)
from squid.core.records.application.preview import PreviewRecord, RecordKey, preview_record
from squid.core.records.application.restrictions import (
    category_identity,
    matching_restrictions,
    observed_thresholds,
    restriction_choice_groups,
    restriction_combinations,
    serialize_category_value,
)
from squid.core.records.application.snapshots import RecordSnapshot
from squid.core.records.domain import (
    BuildKind,
    Candidate,
    DoorCategory,
    ExtenderCategory,
    FormattedTitle,
    RecordCriterion,
    RecordResolution,
    RulesTitleFormatter,
    TitleFormatter,
    VersionScope,
)
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.door_evidence import DoorExpansionSource, DoorRecordEvidence
from squid.core.records.domain.models import DOOR_TIMING_METHODS, EXTENDER_TIMING_METHODS, MaterializationSource
from squid.core.records.domain.resolution import resolve_record
from squid.core.records.errors import NoMatchingRecordCategoryError, RecordDefinitionNotFoundError
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.domain import Edition
from squid.core.worker_context import worker_execution, worker_scope
from squid_i18n import md_tr

_BATCH_SIZE = 200
"""How many queued items of one kind a worker claims and publishes together."""


class RecordAdministrationService:
    """Authorize staff record maintenance: the version pin, rebuilds and the backstop."""

    def __init__(
        self,
        computation: RecordComputationService,
        permissions: PermissionService,
        *,
        uow_factory: UnitOfWorkFactory[RecordUnitOfWork],
    ) -> None:
        self._computation = computation
        self._permissions = permissions
        self._uow_factory = uow_factory

    async def rebuild(
        self,
        *,
        context: ActingContext,
        kinds: Sequence[BuildKind],
    ) -> RebuildSummary:
        """Refresh the current release and recompute every record of `kinds`."""
        with context.scope():
            await self._permissions.require(context.effective, RECORD_ENTRY_REBUILD)
            async with self._uow_factory() as uow:
                await uow.records.refresh_current_version()
                await uow.commit()
            return await self._computation.rebuild(kinds=kinds, context=context)

    async def request_backstop(self, *, kinds: Sequence[BuildKind], context: ActingContext) -> None:
        """Queue a full recompute of `kinds` that reports every unexplained difference as drift."""
        with context.scope():
            await self._permissions.require(context.effective, RECORD_ENTRY_REBUILD)
            async with self._uow_factory() as uow:
                await uow.records.request_full_recompute(kinds, target=RecomputeTarget.BACKSTOP)
                await uow.commit()


class RecordComputationService:
    """Compare approved builds and publish the records a change affects.

    Categories group builds by features such as door size and restrictions.
    Within each category, the record criterion selects the comparison: first,
    fastest, smallest, or a combination. An all-time scope considers every
    approved candidate; a current scope considers those supporting the pinned
    Minecraft version. A record without competitors has no result: it retires,
    and comes back if a competitor appears.

    Work arrives through the recompute queue, one batch of one kind at a time.
    A batch captures the kind's candidates, works out which categories its
    changes can affect (see `ScopeCategories.affected`), recomputes those, and
    publishes them in one transaction. A full batch recomputes every category;
    it runs after rules, version pin and tag changes, and as a backstop that
    reports drift: differences the affected sets should have caught.
    """

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory[RecordUnitOfWork],
        formatter: TitleFormatter | None = None,
        category_limit: int = 8,
    ) -> None:
        self._uow_factory = uow_factory
        self._formatter = formatter or RulesTitleFormatter()
        self._category_limit = category_limit
        self._compute_limiter = anyio.CapacityLimiter(1)

    @application_operation
    async def rebuild(
        self, *, kinds: Sequence[BuildKind] = (BuildKind.DOOR, BuildKind.EXTENDER), context: ActingContext
    ) -> RebuildSummary:
        """Recompute and publish every record of `kinds`, without reporting drift."""
        summary = RebuildSummary()
        for kind in kinds:
            snapshot = await self._capture(kind, None)
            batch = await self._compute(snapshot)
            async with self._uow_factory() as uow:
                summary += await uow.records.publish(batch)
                await uow.commit()
        return summary

    async def _capture(self, kind: BuildKind, lease: RecomputeLease | None) -> RecordSnapshot:
        """Read one consistent view of a kind's inputs; without a lease, prepare a full batch."""
        full = lease is None or lease.full
        builds = frozenset() if lease is None else lease.builds
        async with self._uow_factory() as uow:
            await uow.record_candidates.begin_computation()
            revision = await uow.records.active_rules_revision_id()
            pin = await uow.records.active_current_version_id()
            snapshot = RecordSnapshot(
                rules_revision_id=revision,
                kind=kind,
                version_ids=tuple(dict.fromkeys((None, pin))),
                bedrock_pin=await uow.records.active_current_version_id("Bedrock"),
                sources=tuple(await uow.record_candidates.list_confirmed(kind)),
                requested=tuple(await uow.records.list_requested_categories(kind)),
                captured_at=datetime.now(UTC),
                input_generation=await uow.records.input_generation(kind),
                full=full,
                changed_builds=builds,
                targets=await uow.records.record_categories(lease.records) if lease is not None else frozenset(),
                prior=await uow.records.prior_publication(kind, builds),
                expected_builds=await uow.records.pending_builds(kind)
                if lease is not None and lease.backstop
                else None,
            )
            await uow.commit()
        return snapshot

    async def _compute(self, snapshot: RecordSnapshot) -> ComputationBatch:
        """Run `compute_snapshot` in a worker thread, one computation at a time."""
        # Non-abandoning cancellation keeps the capacity token until arithmetic
        # finishes, so repeated cancelled requests cannot spawn unbounded work.
        return await anyio.to_thread.run_sync(self.compute_snapshot, snapshot, limiter=self._compute_limiter)

    async def preview(
        self,
        snapshot: RecordSnapshot,
        proposed: CandidateBuild,
        identities: dict[RecordKey, int],
    ) -> tuple[PreviewRecord, ...]:
        """Resolve categories twice, before and after replacing the proposed build."""

        def compare_edition(snapshot: RecordSnapshot, edition: Edition) -> tuple[PreviewRecord, ...]:
            if edition not in proposed.editions:
                return ()
            build_id = proposed.candidate.build_id
            competitors = (source for source in snapshot.sources if source.candidate.build_id != build_id)
            after = replace(snapshot, sources=(*competitors, proposed))
            rows: list[PreviewRecord] = []
            for version in snapshot.version_ids:
                scoped = tuple(
                    source for source in snapshot.sources if version is None or version in source.version_ids
                )
                for key, category in self.scope_categories(after, version, edition).categories.items():
                    if not any(candidate.build_id == build_id for candidate in category.candidates):
                        continue
                    previous = self.requested_category(category.identity, scoped, competing_only=True)
                    existing = (
                        {record.criterion: record for record in self._resolve_category(snapshot, version, previous)}
                        if previous
                        else {}
                    )
                    rows.extend(
                        preview_record(
                            record,
                            existing.get(record.criterion),
                            build_id,
                            identities.get((version, key, record.criterion)),
                        )
                        for record in self._resolve_category(after, version, category, include_empty=True)
                    )
            return tuple(sorted(rows, key=lambda row: (row.version_id or 0, row.category_key, row.criterion)))

        def compare() -> tuple[PreviewRecord, ...]:
            return (
                *compare_edition(snapshot.for_edition("Java"), "Java"),
                *compare_edition(snapshot.for_edition("Bedrock"), "Bedrock"),
            )

        return await anyio.to_thread.run_sync(compare, limiter=self._compute_limiter)

    def compute_snapshot(self, snapshot: RecordSnapshot) -> ComputationBatch:
        """Calculate a batch using only detached in-memory inputs."""
        java = self._compute_edition(snapshot.for_edition("Java"), "Java")
        bedrock = self._compute_edition(snapshot.for_edition("Bedrock"), "Bedrock")
        return replace(
            java,
            categories=java.categories | bedrock.categories,
            records=java.records + bedrock.records,
            door_competitions=(*java.door_competitions, *bedrock.door_competitions)
            if java.door_competitions is not None and bedrock.door_competitions is not None
            else None,
            expected=None if java.expected is None else java.expected | (bedrock.expected or frozenset()),
        )

    def _compute_edition(self, snapshot: RecordSnapshot, edition: Edition) -> ComputationBatch:
        prior = snapshot.prior
        affected: set[ScopedCategory] = set()
        expected: set[ScopedCategory] | None = set() if snapshot.expected_builds is not None else None
        records: list[ComputedRecordResult] = []
        for version_id in snapshot.version_ids:
            scope = self.scope_categories(snapshot, version_id, edition)
            targets = {key for version, key in snapshot.targets if version == version_id}
            if snapshot.full:
                keys = scope.categories.keys() | {key for version, key in prior.live if version == version_id}
            else:
                keys = scope.affected(snapshot.changed_builds, prior) | targets
            if expected is not None and snapshot.expected_builds is not None:
                expected.update((version_id, key) for key in scope.affected(snapshot.expected_builds, prior) | targets)
            affected.update((version_id, key) for key in keys)
            for key in sorted(keys):
                category = scope.categories.get(key)
                if category is not None:
                    records.extend(self._resolve_category(snapshot, version_id, category))
        if snapshot.full:
            # Only all-time and the pinned version are maintained; other versions retire.
            affected.update(category for category in prior.live if category[0] not in snapshot.version_ids)
        return ComputationBatch(
            rules_revision_id=snapshot.rules_revision_id,
            kind=snapshot.kind,
            input_generation=snapshot.input_generation,
            categories=frozenset(affected),
            records=tuple(records),
            expected=None if expected is None else frozenset(expected),
            full=snapshot.full,
            door_competitions=compute_door_competitions(snapshot, edition, category_limit=self._category_limit)
            if snapshot.kind is BuildKind.DOOR and (snapshot.full or snapshot.changed_builds)
            else None,
        )

    def scope_categories(self, snapshot: RecordSnapshot, version_id: int | None, edition: Edition) -> ScopeCategories:
        """Find every category and its members in one version scope, without resolving records."""
        kind = snapshot.kind
        scoped = tuple(c for c in snapshot.sources if version_id is None or version_id in c.version_ids)
        # Only observed fixed openings seed eager categories. Explicit requests
        # add individual openings; a family's measured example never seeds one.
        fixed = tuple(c for c in scoped if c.expansion is None)
        base_keys = {c.candidate.build_id: _base_key(c) for c in fixed}
        requested_bases = frozenset(identity.base_key for identity in snapshot.requested)
        concrete = set(base_keys.values()) | requested_bases
        projected = tuple(
            projection
            for candidate in scoped
            if candidate.expansion is not None
            for base_key in sorted(concrete)
            if (projection := family_at_category(candidate, CategoryIdentity(kind, base_key, ()), competing_only=True))
            is not None
        )
        contributors = (*fixed, *projected)
        categories = self._eager_categories(kind, contributors, edition)
        for identity in snapshot.requested:
            category = self.requested_category(identity, scoped, competing_only=True)
            if category is not None:
                categories[identity.key] = category
        thresholds: dict[int, frozenset[Threshold]] = {}
        for source in contributors:
            values = frozenset(
                (tag.id, serialize_category_value(tag.assigned_value))
                for tag in source.restrictions
                if tag.assigned_value is not None and tag.record_operator is not None
            )
            if values:
                build_id = source.candidate.build_id
                thresholds[build_id] = thresholds.get(build_id, frozenset()) | values
        return ScopeCategories(
            version_id=version_id,
            categories=categories,
            thresholds=thresholds,
            base_keys=base_keys,
            requested_bases=requested_bases,
        )

    def _resolve_category(
        self,
        snapshot: RecordSnapshot,
        version_id: int | None,
        category: CategoryCandidates,
        *,
        include_empty: bool = False,
    ) -> list[ComputedRecordResult]:
        """Resolve each criterion of a category, leaving out criteria without competitors."""
        kind = snapshot.kind
        scope = VersionScope.ALL_TIME if version_id is None else VersionScope.UP_TO_DATE
        ids = {candidate.build_id for candidate in category.candidates}
        sources = tuple(
            source
            for source in snapshot.sources
            if source.candidate.build_id in ids and (version_id is None or version_id in source.version_ids)
        )
        families = tuple(source for source in sources if source.expansion is not None)
        evaluation: LiveDoorRecord | None = None
        records: list[ComputedRecordResult] = []
        for criterion in _base_titles(kind):
            evidence = None
            query = door_category_lookup(category.identity, criterion=criterion, version_id=version_id)
            if query is not None:
                evaluation = (
                    evaluate_door_record(query, sources, evaluated_at=snapshot.captured_at)
                    if evaluation is None
                    else resolve_door_configurations(
                        query, evaluation.configurations, evaluated_at=evaluation.evaluated_at
                    )
                )
                if families or criterion is RecordCriterion.FRONTIER:
                    evidence = DoorRecordEvidence(
                        evaluation=evaluation,
                        sources=tuple(
                            DoorExpansionSource(build_id=s.candidate.build_id, expansion=s.expansion)
                            for s in families
                            if s.expansion is not None
                        ),
                    )
            if criterion is RecordCriterion.FRONTIER:
                if not category.dimensions or (kind is BuildKind.DOOR and evidence is None):
                    continue
                record = compute_frontier_record(
                    category, scope, version_id, self._formatter, evidence, _timing_methods(kind)
                )
                if record.resolution or include_empty:
                    records.append(record)
                continue
            resolution = (
                evaluation.resolution
                if query is not None and evaluation is not None
                else _resolve_record(criterion, kind, category.candidates)
            )
            if not resolution and not include_empty:
                continue
            if evidence is not None:
                chronology = DoorHolderHistory.reconstruct(evidence.evaluation)
                history, history_complete = chronology.periods, chronology.complete
            else:
                history = reconstruct_history(criterion, _timing_methods(kind), category.candidates)
                history_complete = all(candidate.completion_at is not None for candidate in category.candidates)
            records.append(
                ComputedRecordResult(
                    criterion=criterion,
                    scope=scope,
                    version_id=version_id,
                    category=category,
                    title=self._formatter.format_record(criterion, category.category_text),
                    resolution=resolution,
                    history=history,
                    history_complete=history_complete,
                    door_evidence=evidence,
                )
            )
        return records

    async def process_queue(self, *, context: ActingContext, limit: int = 20) -> QueueProcessSummary:
        """Process up to `limit` batches; publication also acknowledges each batch.

        Each batch holds one kind, and a kind is never claimed by two workers at
        once. A failed batch backs off while other kinds continue. A change
        queued during computation replaces its item's claim token, so the
        acknowledgement leaves it pending.
        """
        with worker_scope(context):
            kinds: list[BuildKind] = []
            summary = RebuildSummary()
            failures: list[Exception] = []
            for _ in range(limit):
                async with self._uow_factory() as uow:
                    lease = await uow.records.claim_recompute(limit=_BATCH_SIZE)
                    await uow.commit()
                if lease.kind is None:
                    break
                with worker_execution("record-maintenance", next(iter(lease.claim_tokens), None)):
                    try:
                        batch = await self._compute(await self._capture(lease.kind, lease))
                        async with self._uow_factory() as uow:
                            summary += await uow.records.publish(batch)
                            await uow.records.complete_recompute(lease)
                            await uow.commit()
                    except Exception as error:
                        async with self._uow_factory() as uow:
                            await uow.records.fail_recompute(lease, str(error))
                            await uow.commit()
                        failures.append(error)
                        continue
                    kinds.append(lease.kind)
            if failures:
                raise failures[0]
            return QueueProcessSummary(kinds=tuple(dict.fromkeys(kinds)), rebuild=summary if kinds else None)

    @application_operation
    async def inspect(self, stored: StoredRecord, *, context: ActingContext) -> RecordInspection:
        """Compute one stored record from current builds, without publishing, and compare the two."""
        record_id = stored.record_id
        lease = RecomputeLease(kind=stored.kind, records=frozenset({record_id}))
        snapshot = await self._capture(stored.kind, lease)
        batch = await self._compute(snapshot)
        category = (stored.version_id, stored.category_key)
        computed = next(
            (
                record
                for record in batch.records
                if (record.version_id, record.category.identity.key) == category
                and record.criterion is stored.criterion
            ),
            None,
        )
        identity = CategoryIdentity.from_key(stored.category_key)
        edition = identity.edition if identity else "Java"
        scope = self.scope_categories(snapshot.for_edition(edition), stored.version_id, edition)
        members = scope.categories.get(stored.category_key)
        member_ids = {candidate.build_id for candidate in members.candidates} if members is not None else set()
        return RecordInspection(
            record_id=record_id,
            catalogue_name=stored.catalogue_name,
            published_holder_ids=stored.holder_build_ids,
            computed_holder_ids=computed.resolution.holder_ids if computed is not None else (),
            published_gaps=stored.gaps,
            published_frontier=stored.frontier,
            computed_frontier=computed.frontier if computed else None,
            computed_gaps=computed.resolution.gaps if computed is not None else (),
            members_gained=tuple(sorted(member_ids - set(stored.member_build_ids))),
            members_lost=tuple(sorted(set(stored.member_build_ids) - member_ids)),
        )

    async def queue_backstop(self, *, context: ActingContext) -> None:
        """Queue the scheduled full recompute of every kind that checks the affected sets."""
        with worker_scope(context):
            async with self._uow_factory() as uow:
                await uow.records.request_full_recompute(
                    (BuildKind.DOOR, BuildKind.EXTENDER), target=RecomputeTarget.BACKSTOP
                )
                await uow.commit()

    def _eager_categories(
        self,
        kind: BuildKind,
        candidates: Sequence[CandidateBuild],
        edition: Edition,
    ) -> dict[str, CategoryCandidates]:
        """Generate categories from observed restrictions, bounded by category_limit.

        A build can compete in several categories, including the unrestricted one.
        The limit bounds combinations generated here; explicitly requested exact
        categories are added separately so the limit does not hide those results.
        """
        grouped: dict[str, list[tuple[CandidateBuild, tuple[CandidateTag, ...]]]] = defaultdict(list)
        thresholds = observed_thresholds(candidates)
        for source in candidates:
            choices = restriction_choice_groups(source, thresholds)
            for selected in restriction_combinations(choices, max_size=self._category_limit):
                identity = category_identity(kind, _base_key(source), selected, edition)
                grouped[identity.key].append((source, selected))
        return {
            key: self._make_category(items, edition, source=MaterializationSource.EAGER)
            for key, items in grouped.items()
        }

    def door_range_candidates(
        self, request: DoorRangeQuery, sources: Sequence[CandidateBuild]
    ) -> tuple[CandidateBuild, ...]:
        """Apply point-lookup tag rules while retaining real opening domains."""
        size = f"{request.minimum}x{request.height}" + (f"x{request.depth}" if request.depth != 1 else "")
        category_sources = tuple(
            replace(source, door=replace(source.door, size=size)) for source in sources if source.door is not None
        )
        category = self.requested_category(
            request.identity_for_opening((request.minimum, request.height, request.depth)), category_sources
        )
        matched_ids = {candidate.build_id for candidate in category.candidates} if category is not None else set()
        return tuple(
            source.for_edition(request.edition) for source in sources if source.candidate.build_id in matched_ids
        )

    def requested_category(
        self,
        identity: CategoryIdentity,
        candidates: Sequence[CandidateBuild],
        *,
        competing_only: bool = False,
    ) -> CategoryCandidates | None:
        """Build the category for one requested exact category, or None if no candidate qualifies.

        With competing_only, families proven absent from the category's opening do
        not qualify; see family_at_category.
        """
        items: list[tuple[CandidateBuild, tuple[CandidateTag, ...]]] = []
        requested_values = {tag_id: (operator, value) for tag_id, operator, value in identity.restriction_values}
        for source in candidates:
            if identity.edition not in source.editions:
                continue
            source = source.for_edition(identity.edition)
            if source.expansion is not None:
                projected = family_at_category(source, identity, competing_only=competing_only)
                if projected is None:
                    continue
                source = projected
            if _base_key(source) == identity.base_key:
                selected = matching_restrictions(
                    {tag.id: tag for tag in source.restrictions}, identity.restriction_ids, requested_values
                )
                if selected is not None:
                    items.append((source, selected))
        return (
            self._make_category(items, identity.edition, source=MaterializationSource.PUBLIC_LOOKUP) if items else None
        )

    def _make_category(
        self,
        items: Sequence[tuple[CandidateBuild, tuple[CandidateTag, ...]]],
        edition: Edition,
        *,
        source: str,
    ) -> CategoryCandidates:
        first, restrictions = items[0]
        category = _category_with_restrictions(first, restrictions)
        tags = tuple(sorted((*first.types, *restrictions), key=lambda tag: (tag.kind, tag.id)))
        category = replace(
            category,
            tags=tuple(
                TitleTag(
                    tag.restriction_type or "pattern",
                    tag.category_name,
                    tag.id,
                    tag.title_rank,
                    tuple((locale, replace(tag, name=label).category_name) for locale, label in tag.translations),
                )
                for tag in tags
            ),
        )
        category_text = (
            self._formatter.format_door(category)
            if isinstance(category, DoorCategory)
            else self._formatter.format_extender(category)
        )
        if edition == "Bedrock":
            category_text = replace(
                category_text,
                subtitle_tokens=(*category_text.subtitle_tokens, TitleToken("Bedrock", TitleSection.MISCELLANEOUS)),
            )
        identity = category_identity(first.kind, _base_key(first), restrictions, edition)
        dimensions: tuple[int, ...] = ()
        if isinstance(category, DoorCategory):
            axes = category.size.split("x")
            if len(axes) in (2, 3) and all(axis.isdecimal() for axis in axes):
                dimensions = tuple(map(int, axes))
        elif category.length is not None:
            dimensions = (category.length,)
        return CategoryCandidates(
            identity=identity,
            tags=tags,
            category_text=category_text,
            candidates=tuple(item[0].candidate for item in items),
            dimensions=dimensions,
            source=MaterializationSource.PUBLIC_LOOKUP if source == "public_lookup" else MaterializationSource.EAGER,
        )

    def format_record_titles(self, category: CategoryCandidates) -> dict[RecordCriterion, FormattedTitle]:
        """Format a record name for each criterion in this category."""
        return {
            criterion: self._formatter.format_record(criterion, category.category_text)
            for criterion in _base_titles(category.identity.kind)
        }


class RecordService:
    """Query published records, add exact categories, and inspect or requeue records.

    Automatic computation bounds the number of restriction combinations it
    generates. A lookup can request a more specific category; if a confirmed
    build qualifies, the service saves it and queues its records.
    """

    def __init__(
        self,
        computation: RecordComputationService,
        *,
        permissions: PermissionService,
        uow_factory: UnitOfWorkFactory[RecordUnitOfWork],
    ) -> None:
        self._uow_factory = uow_factory
        self._computation = computation
        self._permissions = permissions

    @application_operation
    async def gaps(self, *, kind: BuildKind | None = None, context: ActingContext) -> Sequence[RecordGap]:
        """Return decisive facts missing from current record results."""
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            return await uow.records.list_gaps(kind=kind)

    @application_operation
    async def title_gaps(
        self, *, kind: BuildKind | None = None, context: ActingContext
    ) -> Sequence[RecordNameDiagnostic]:
        """Return current record names requiring tag review."""
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            return await uow.records.list_title_gaps(kind=kind)

    @application_operation
    async def get(self, result_id: int, *, context: ActingContext) -> PublishedRecordResult | None:
        """Return one current record result."""
        async with self._uow_factory() as uow:
            return await uow.records.get_published_record(result_id)

    @application_operation
    async def request_recompute(self, record_id: int, *, context: ActingContext) -> bool:
        """Queue every criterion of a record's category; return False for an unknown record."""
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            queued = await uow.records.request_record_recompute(record_id)
            await uow.commit()
        return queued

    @application_operation
    async def request_definition_recompute(self, definition_id: int, *, context: ActingContext) -> None:
        """Queue the record a definition names, as diagnostics identify records by definition."""
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            record_id = await uow.records.definition_record_id(definition_id)
            if record_id is None:
                raise RecordDefinitionNotFoundError(definition_id)
            await uow.records.request_record_recompute(record_id)
            await uow.commit()

    @application_operation
    async def lookup_or_materialize(self, request: RecordLookupRequest, *, context: ActingContext) -> int:
        """Save a valid exact category and queue its records; return how many were queued.

        A saved category is kept in every maintained version scope, so it needs a
        qualifying build in some version but not in each one.
        """
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            await uow.record_candidates.begin_computation()
            source = tuple(await uow.record_candidates.list_confirmed(request.kind))
            identity = CategoryIdentity(
                request.kind,
                request.base_key,
                tuple(sorted(request.restriction_ids)),
                tuple(sorted(request.restriction_values)),
                request.edition,
            )
            category = self._computation.requested_category(identity, source, competing_only=True)
            if category is None:
                raise NoMatchingRecordCategoryError(kind=request.kind.value, base_key=request.base_key)
            rules_revision_id = await uow.records.active_rules_revision_id()
            queued = await uow.records.save_requested_category(
                rules_revision_id, identity, self._computation.format_record_titles(category)
            )
            await uow.commit()
        return queued

    @application_operation
    async def inspect(self, record_id: int, *, context: ActingContext) -> RecordInspection | None:
        """Compute one record from current builds and compare it with what is published.

        Nothing is published. The comparison covers holders, gaps and the members
        of the record's category.
        """
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            stored = await uow.records.stored_record(record_id)
        if stored is None:
            return None
        return await self._computation.inspect(stored, context=context)

    @application_operation
    async def recompute_queue(
        self, *, selector: PageSelector, page_size: int, context: ActingContext
    ) -> Page[RecomputeItem]:
        """Return pending and failed recompute requests, oldest first."""
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            return await uow.records.list_recompute_queue(selector=selector, page_size=page_size)

    @application_operation
    async def drift(
        self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20, context: ActingContext
    ) -> Page[RecordDrift]:
        """Return backstop differences, newest first."""
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            return await uow.records.list_drift(selector=selector, page_size=page_size)


class PublicRecordQueryService:
    """Combine records with their holders' public build summaries."""

    def __init__(self, builds: RecordBuildReader, *, uow_factory: UnitOfWorkFactory[PublicRecordUnitOfWork]) -> None:
        self._uow_factory = uow_factory
        self._builds = builds

    async def list_page(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordListSort = RecordListSort.ID,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int = 20,
        context: ActingContext,
    ) -> Page[PublicRecordSummary]:
        """Return one page of current results in display order, with one summary load for the page."""
        async with self._uow_factory() as uow:
            page = await uow.records.list_published_records(
                selector=selector, sort=sort, filters=filters, page_size=page_size
            )
        holder_ids = tuple(dict.fromkeys(build_id for record in page.items for build_id in record.holder_build_ids))
        builds = {build.id: build for build in await self._builds.get_public_summaries(holder_ids, context=context)}
        items = tuple(PublicRecordSummary.with_builds(record, builds) for record in page.items)
        return Page(items, page.total, page.next, page.prev)

    async def list_categories(
        self,
        *,
        version_scope: VersionScope,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int = 20,
        context: ActingContext,
    ) -> tuple[Page[RecordCategorySummary], RecordCategoryChoices]:
        """Return one page of categories in a version scope, and what the listing could be narrowed to.

        `filters.version_scopes` is replaced by `version_scope`. Other filters apply to the
        records shown, so a criterion filter leaves the other criteria out of each category.
        """
        filters = replace(filters, version_scopes=(version_scope,))
        async with self._uow_factory() as uow:
            page = await uow.records.list_record_categories(
                selector=selector, sort=sort, filters=filters, page_size=page_size
            )
            choices = await uow.records.record_category_choices(filters=filters)
            door = any(records[0].build_kind is BuildKind.DOOR for records in page.items)
            ranges = await uow.record_ranges.list_registered() if door else ()
        holder_ids = tuple(
            dict.fromkeys(
                build_id for records in page.items for record in records for build_id in record.holder_build_ids
            )
        )
        mentions = {
            mention.build_id: mention for mention in await self._builds.get_public_mentions(holder_ids, context=context)
        }
        items = tuple(
            replace(
                RecordCategorySummary.of(records, mentions),
                range_query_id=_covering_range(ranges, records[0]),
            )
            for records in page.items
        )
        return Page(items, page.total, page.next, page.prev), choices

    async def holder_changes(
        self,
        *,
        version_scope: VersionScope,
        filters: RecordListFilters = ALL_RECORDS,
        limit: int = 5,
        context: ActingContext,
    ) -> tuple[RecordHolderChange, ...]:
        """Return the latest new, tied, or broken records in a version scope, newest first."""
        async with self._uow_factory() as uow:
            changes = await uow.records.list_holder_changes(
                filters=replace(filters, version_scopes=(version_scope,)), limit=limit
            )
        ids = tuple(
            dict.fromkeys(
                id for change in changes for id in (*change.holder_build_ids, *change.previous_holder_build_ids)
            )
        )
        builds = {build.id: build for build in await self._builds.get_public_summaries(ids, context=context)}
        return tuple(change.with_builds(builds) for change in changes)

    async def get(self, record_id: int, *, context: ActingContext) -> PublicRecordDetail | None:
        """Return a record's current result, or its retired state, with the builds it names.

        Raise `DataIntegrityError` when a current result has no holders or any
        holder is unavailable in the public catalogue.
        """
        async with self._uow_factory() as uow:
            result = await uow.records.get_latest_record(record_id)
            if result is None:
                return None
            history = await uow.records.get_record_history(record_id)
            siblings = await uow.records.list_siblings(record_id)
            ranges = await uow.record_ranges.list_registered() if result.build_kind is BuildKind.DOOR else ()
        if result.result_id is not None and not result.holder_build_ids:
            msg = "A current record result has no holders."
            raise DataIntegrityError(msg, context={"record_id": record_id, "result_id": result.result_id})
        gap_ids = dict.fromkeys(gap.build_id for gap in result.gaps)
        history_ids = dict.fromkeys(build_id for period in history for build_id in period.build_ids)
        named_ids = tuple(dict.fromkeys((*result.holder_build_ids, *result.tied_build_ids, *gap_ids, *history_ids)))
        found = await self._builds.get_public_summaries(named_ids, context=context)
        by_id = {build.id: build for build in found}
        unavailable_ids = [build_id for build_id in result.holder_build_ids if build_id not in by_id]
        if unavailable_ids:
            msg = "A published record references holder builds that are unavailable to the public catalogue."
            raise DataIntegrityError(
                msg,
                context={"record_id": record_id, "unavailable_holder_build_ids": unavailable_ids},
            )
        detail = PublicRecordDetail.with_builds(result, by_id, history, siblings)
        return replace(detail, range_query_id=_covering_range(ranges, result))


def _covering_range(ranges: Sequence[tuple[int, DoorRangeQuery]], record: PublishedRecordResult) -> int | None:
    """Return the newest registered range query whose widths include a door record's opening."""
    return max(
        (
            query_id
            for query_id, query in ranges
            if query.covers(record.category_key, record.version_scope, record.version_id)
        ),
        default=None,
    )


def _base_key(source: CandidateBuild) -> str:
    type_key = ",".join(str(tag.id) for tag in sorted(source.types, key=lambda tag: tag.id))
    if source.door is not None:
        door = source.door
        return "|".join(("door", door.size, f"t[{type_key}]", door.orientation))
    if source.extender is not None:
        extender = source.extender
        return "|".join(
            (
                "extender",
                extender.orientation,
                str(extender.length),
                f"t[{type_key or ','.join(extender.types)}]",
            )
        )
    build_id = source.candidate.build_id
    raise DataIntegrityError(
        md_tr(
            t"records-candidate-no-typed = Candidate {build_id!s} has no typed category facts.",
        )
    )


def _category_with_restrictions(
    source: CandidateBuild,
    restrictions: Sequence[CandidateTag],
) -> DoorCategory | ExtenderCategory:
    wiring = tuple(tag.category_name for tag in restrictions if tag.restriction_type == "wiring-placement")
    animated = tuple(tag.category_name for tag in restrictions if tag.restriction_type == "animated")
    components = tuple(tag.category_name for tag in restrictions if tag.restriction_type == "component")
    miscellaneous = tuple(tag.category_name for tag in restrictions if tag.restriction_type == "miscellaneous")
    if source.door is not None:
        return replace(
            source.door,
            wiring_restrictions=wiring,
            animated_restrictions=animated,
            component_restrictions=components,
            miscellaneous_restrictions=miscellaneous,
        )
    if source.extender is not None:
        return replace(
            source.extender,
            wiring_restrictions=wiring,
            component_restrictions=components,
            miscellaneous_restrictions=miscellaneous,
        )
    build_id = source.candidate.build_id
    raise DataIntegrityError(
        md_tr(
            t"records-candidate-no-typed = Candidate {build_id!s} has no typed category facts.",
        )
    )


def _timing_methods(kind: BuildKind) -> tuple[str, ...]:
    if kind is BuildKind.DOOR:
        return tuple(DOOR_TIMING_METHODS)
    if kind is BuildKind.EXTENDER:
        return tuple(EXTENDER_TIMING_METHODS)
    kind_name = kind.value
    raise InvalidStateError(
        md_tr(
            t"records-fastest-records-unsupported = Fastest records are not supported for {kind_name}.",
        )
    )


def _base_titles(kind: BuildKind) -> tuple[RecordCriterion, ...]:
    shared = (
        RecordCriterion.FASTEST,
        RecordCriterion.SMALLEST,
        RecordCriterion.FASTEST_SMALLEST,
        RecordCriterion.SMALLEST_FASTEST,
        RecordCriterion.FRONTIER,
    )
    if kind is BuildKind.DOOR:
        return (RecordCriterion.FIRST, *shared)
    if kind is BuildKind.EXTENDER:
        return shared
    kind_name = kind.value
    raise InvalidStateError(md_tr(t"records-records-not-supported = Records are not supported for {kind_name}."))


def _resolve_record(
    criterion: RecordCriterion,
    kind: BuildKind,
    candidates: Iterable[Candidate],
) -> RecordResolution:
    return resolve_record(criterion, candidates, _timing_methods(kind))
