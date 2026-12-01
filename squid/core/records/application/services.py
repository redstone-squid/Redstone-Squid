"""Record computation orchestration."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime

import anyio

from squid.core.actors import ActingContext, application_operation
from squid.core.errors import DataIntegrityError, InvalidStateError
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import RECORD_ENTRY_INSPECT, RECORD_ENTRY_REBUILD
from squid.core.records.application.door_categories import door_category_lookup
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
    RecordNameDiagnostic,
)
from squid.core.records.application.planning import RecordPlanner
from squid.core.records.application.ports import (
    PublicRecordUnitOfWork,
    RecomputeLease,
    RecordBuildReader,
    RecordUnitOfWork,
    StoredRecord,
)
from squid.core.records.application.preview import PreviewRecord, RecordKey, preview_record
from squid.core.records.application.regional_records import compute_door_regions
from squid.core.records.application.release_history import compute_release_periods
from squid.core.records.application.snapshots import RecordSnapshot
from squid.core.records.domain import (
    BuildKind,
    FormattedTitle,
    RecordCriterion,
    RulesTitleFormatter,
    TitleFormatter,
    VersionScope,
)
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.door_evidence import DoorParameterizationSource, DoorRecordEvidence
from squid.core.records.domain.models import DOOR_TIMING_METHODS, EXTENDER_TIMING_METHODS
from squid.core.records.domain.resolution import resolve_record
from squid.core.records.errors import NoMatchingRecordCategoryError, RecordNotFoundError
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
        self.planner = RecordPlanner(self._formatter, category_limit)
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
                bedrock_version_ids=await uow.record_candidates.bedrock_version_ids(),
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
        def compute_publication() -> ComputationBatch:
            return replace(self.compute_snapshot(snapshot), release_periods=compute_release_periods(snapshot, self))

        return await anyio.to_thread.run_sync(compute_publication, limiter=self._compute_limiter)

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
            after = replace(snapshot, sources=(*competitors, proposed.for_edition(edition)))
            rows: list[PreviewRecord] = []
            for version in snapshot.version_ids:
                scoped = tuple(
                    source for source in snapshot.sources if version is None or version in source.version_ids
                )
                for key, category in self.planner.scope_categories(after, version, edition).categories.items():
                    if not any(candidate.build_id == build_id for candidate in category.candidates):
                        continue
                    previous = self.planner.requested_category(category.identity, scoped, competing_only=True)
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
        editions: tuple[Edition, ...] = ("Java", "Bedrock")
        plans = tuple(self.planner.plan(snapshot, edition) for edition in editions)
        records = tuple(
            record
            for plan in plans
            for version_id, category in plan.categories_to_rank
            for record in self._resolve_category(plan.snapshot, version_id, category)
        )
        return ComputationBatch(
            rules_revision_id=snapshot.rules_revision_id,
            kind=snapshot.kind,
            input_generation=snapshot.input_generation,
            affected_categories=frozenset(category for plan in plans for category in plan.affected_categories),
            records=records,
            expected_changes=frozenset(category for plan in plans for category in plan.expected_changes or ())
            if snapshot.expected_builds is not None
            else None,
            full=snapshot.full,
            door_regions=tuple(
                result
                for plan in plans
                if plan.refresh_door_regions
                for result in compute_door_regions(
                    plan.snapshot, plan.edition, category_limit=self.planner.category_limit
                )
            )
            if any(plan.refresh_door_regions for plan in plans)
            else None,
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
        families = tuple(source for source in sources if source.parameterization is not None)
        evaluation: LiveDoorRecord | None = None
        records: list[ComputedRecordResult] = []
        for criterion in _record_criteria(kind):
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
                            DoorParameterizationSource(
                                build_id=s.candidate.build_id, parameterization=s.parameterization
                            )
                            for s in families
                            if s.parameterization is not None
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
                else resolve_record(criterion, category.candidates, _timing_methods(kind))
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
        batch = await anyio.to_thread.run_sync(self.compute_snapshot, snapshot, limiter=self._compute_limiter)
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
        scope = self.planner.scope_categories(snapshot.for_edition(edition), stored.version_id, edition)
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

    def format_record_titles(self, category: CategoryCandidates) -> dict[RecordCriterion, FormattedTitle]:
        """Format a record name for each criterion in this category."""
        return {
            criterion: self._formatter.format_record(criterion, category.category_text)
            for criterion in _record_criteria(category.identity.kind)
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
    async def restrict_record(self, record_id: int, restrictions: frozenset[int], *, context: ActingContext) -> int:
        """Request the selected record's category with additional restrictions in every maintained scope."""
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            categories = await uow.records.record_categories(frozenset({record_id}))
        for _, key in categories:
            if (identity := CategoryIdentity.from_key(key)) is not None:
                narrowed = replace(
                    identity, restriction_ids=tuple(sorted(restrictions.union(identity.restriction_ids)))
                )
                return await self.lookup_or_materialize(narrowed, context=context)
        raise RecordNotFoundError(record_id)

    @application_operation
    async def lookup_or_materialize(self, identity: CategoryIdentity, *, context: ActingContext) -> int:
        """Save a valid exact category and queue its records; return how many were queued.

        A saved category is kept in every maintained version scope, so it needs a
        qualifying build in some version but not in each one.
        """
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            await uow.record_candidates.begin_computation()
            source = tuple(await uow.record_candidates.list_confirmed(identity.kind))
            category = self._computation.planner.requested_category(identity, source, competing_only=True)
            if category is None:
                raise NoMatchingRecordCategoryError(kind=identity.kind.value, category_key=identity.key)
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


def _record_criteria(kind: BuildKind) -> tuple[RecordCriterion, ...]:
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
