"""Recompute and publish records from approved builds."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime

import anyio

from squid.core.actors import ActingContext, application_operation
from squid.core.errors import InvalidStateError
from squid.core.records.application.door_categories import door_category_lookup
from squid.core.records.application.frontier import compute_frontier_record
from squid.core.records.application.history import DoorHolderHistory, reconstruct_history
from squid.core.records.application.live import (
    LiveDoorRecord,
    evaluate_door_record,
    resolve_door_configurations,
)
from squid.core.records.application.models import (
    CandidateBuild,
    CategoryCandidates,
    ComputationBatch,
    ComputedRecordResult,
    QueueProcessSummary,
    RebuildSummary,
    RecomputeTarget,
    RecordInspection,
)
from squid.core.records.application.planning import RecordPlanner
from squid.core.records.application.ports import (
    RecomputeLease,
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
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.domain import Edition
from squid.core.worker_context import worker_execution, worker_scope
from squid_i18n import md_tr

_BATCH_SIZE = 200
"""How many queued items of one kind a worker claims and publishes together."""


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
