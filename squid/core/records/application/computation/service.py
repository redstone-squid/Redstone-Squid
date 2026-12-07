"""Recompute and publish records from approved builds."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime

import anyio

from squid.core.actors import ActingContext, Actor
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.computation.batch import ComputationBatch, QueueProcessSummary, RebuildSummary
from squid.core.records.application.computation.frontier import compute_frontier_record
from squid.core.records.application.computation.planning import RecordPlanner
from squid.core.records.application.computation.progress import monitor_record_rebuild, record_rebuild_checkpoint
from squid.core.records.application.computation.release_history import ReleaseHistory
from squid.core.records.application.computation.results import (
    CategoryCandidates,
    ComputedRecordResult,
    HolderHistoryEntry,
)
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.doors.categories import door_category_lookup
from squid.core.records.application.doors.live import (
    LiveDoorRecord,
    evaluate_door_record,
    resolve_door_configurations,
)
from squid.core.records.application.doors.region_computation import compute_door_regions
from squid.core.records.application.history import DoorHolderHistory, reconstruct_history
from squid.core.records.application.inspection import RecordInspection
from squid.core.records.application.ports import (
    RecomputeLease,
    RecordUnitOfWork,
    StoredRecord,
)
from squid.core.records.application.preview import PreviewRecord, TitleKey, preview_record
from squid.core.records.domain import (
    BuildKind,
    FormattedTitle,
    RecordCriterion,
    RulesTitleFormatter,
    TitleFormatter,
)
from squid.core.records.domain.categories import CategoryIdentity, ScopedCategory
from squid.core.records.domain.door_evidence import DoorParameterizationSource, DoorRecordEvidence
from squid.core.records.domain.models import RecomputeTarget, RecordRelease
from squid.core.records.domain.resolution import resolve_record
from squid.core.records.domain.rules import record_criteria, timing_methods
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.domain import Edition
from squid.core.worker_context import worker_execution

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
    Computation runs in threads bounded by the process-wide `compute_limiter`.
    """

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory[RecordUnitOfWork],
        formatter: TitleFormatter | None = None,
        category_limit: int = 8,
        compute_limiter: anyio.CapacityLimiter,
        attempts: Callable[[ActingContext], RecordComputationService] | None = None,
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._attempts = attempts or (lambda _attempt: self)
        self._uow_factory = uow_factory
        self._formatter = formatter or RulesTitleFormatter()
        self.planner = RecordPlanner(self._formatter, category_limit)
        self._compute_limiter = compute_limiter

    async def rebuild(self, *, kinds: Sequence[BuildKind] = (BuildKind.DOOR, BuildKind.EXTENDER)) -> RebuildSummary:
        """Recompute and publish every record of `kinds`, without reporting drift."""
        summary = RebuildSummary()
        for kind in kinds:
            snapshot = await self._capture(kind, None)
            batch = await self._compute(snapshot)
            async with self._uow_factory() as uow:
                summary += await uow.record_publication.publish(batch)
                await uow.commit()
        return summary

    async def _capture(self, kind: BuildKind, lease: RecomputeLease | None) -> RecordSnapshot:
        """Read one consistent view of a kind's inputs; without a lease, prepare a full batch."""
        full = lease is None or lease.full
        builds = frozenset() if lease is None else lease.builds
        async with self._uow_factory() as uow:
            await uow.record_candidates.begin_computation()
            revision = await uow.record_settings.active_rules_revision_id()
            releases = await uow.record_publication.catalogue_releases(kind)
            snapshot = RecordSnapshot(
                rules_revision_id=revision,
                kind=kind,
                version_ids=(None, *releases),
                release_names=releases,
                java_pin=await uow.record_settings.active_current_version_id(),
                bedrock_version_ids=await uow.record_candidates.bedrock_version_ids(),
                bedrock_pin=await uow.record_settings.active_current_version_id("Bedrock"),
                sources=tuple(await uow.record_candidates.list_confirmed(kind)),
                requested=tuple(await uow.record_publication.list_requested_categories(kind)),
                captured_at=datetime.now(UTC),
                input_generation=await uow.record_publication.input_generation(kind),
                full=full,
                changed_builds=builds,
                targets=await uow.record_publication.record_categories(lease.records)
                if lease is not None
                else frozenset(),
                prior=await uow.record_publication.prior_publication(kind, builds),
                expected_builds=await uow.record_queue.pending_builds(kind)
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
        releases: Mapping[int, RecordRelease],
    ) -> tuple[tuple[TitleKey, PreviewRecord], ...]:
        """Resolve categories twice, before and after replacing the proposed build.

        `releases` names each version the snapshot ranks. Rows come with their title's
        key and no `record_id`.
        """

        def compare_edition(snapshot: RecordSnapshot, edition: Edition) -> tuple[tuple[TitleKey, PreviewRecord], ...]:
            if edition not in proposed.editions:
                return ()
            build_id = proposed.candidate.build_id
            competitors = (source for source in snapshot.sources if source.candidate.build_id != build_id)
            after = replace(snapshot, sources=(*competitors, proposed.for_edition(edition)))
            rows: list[tuple[TitleKey, PreviewRecord]] = []
            for version in snapshot.version_ids:
                before = self.planner.pool(snapshot, version, edition)
                for key, category in self.planner.build_categories(
                    self.planner.pool(after, version, edition), build_id
                ).items():
                    previous = self.planner.category(before, key)
                    existing = (
                        {
                            record.criterion: record
                            for record in self._resolve_category(snapshot, version, previous, history=False)
                        }
                        if previous
                        else {}
                    )
                    rows.extend(
                        (
                            (key, record.criterion),
                            preview_record(
                                record,
                                existing.get(record.criterion),
                                build_id,
                                None,
                                release=None if version is None else releases[version],
                            ),
                        )
                        for record in self._resolve_category(
                            after, version, category, include_empty=True, history=False
                        )
                    )
            return tuple(
                sorted(
                    rows,
                    key=lambda item: (
                        item[1].release.version_id if item[1].release else 0,
                        item[1].catalogue_name.inline,
                        item[1].criterion,
                    ),
                )
            )

        def compare() -> tuple[tuple[TitleKey, PreviewRecord], ...]:
            return (
                *compare_edition(snapshot.for_edition("Java"), "Java"),
                *compare_edition(snapshot.for_edition("Bedrock"), "Bedrock"),
            )

        return await anyio.to_thread.run_sync(compare, limiter=self._compute_limiter)

    def compute_snapshot(self, snapshot: RecordSnapshot) -> ComputationBatch:
        """Calculate a batch using only detached in-memory inputs.

        Each population is ranked once. Its results are published under every version
        scope it serves and merged into the release history.
        """
        editions: tuple[Edition, ...] = ("Java", "Bedrock")
        plans = tuple(self.planner.plan(snapshot, edition) for edition in editions)
        records: list[ComputedRecordResult] = []
        history = ReleaseHistory()
        affected: set[ScopedCategory] = set(snapshot.prior.live) if snapshot.full else set()
        expected: set[ScopedCategory] = set()
        for plan in plans:
            ranked: set[CategoryIdentity] = set()
            for population in plan.populations:
                record_rebuild_checkpoint("planning categories")
                scope = self.planner.scope_categories(plan.snapshot, population.version_id, plan.edition)
                keys = scope.categories.keys() if plan.keys is None else plan.keys & scope.categories.keys()
                for key in sorted(keys):
                    ranked.add(key)
                    for record in self._resolve_category(plan.snapshot, population.version_id, scope.categories[key]):
                        history.add(population.releases, record)
                        records.extend(record.at_version(version) for version in population.scopes)
                    record_rebuild_checkpoint("ranking categories")
            keys = plan.keys if plan.keys is not None else ranked | {key for _, key in plan.snapshot.prior.live}
            affected.update((version, key) for version in plan.scopes for key in keys)
            expected.update((version, key) for version in plan.scopes for key in plan.expected_keys or ())
        record_rebuild_checkpoint("assembling release history")
        return ComputationBatch(
            rules_revision_id=snapshot.rules_revision_id,
            kind=snapshot.kind,
            input_generation=snapshot.input_generation,
            affected_categories=frozenset(affected),
            records=tuple(records),
            expected_changes=frozenset(expected) if snapshot.expected_builds is not None else None,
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
            release_periods=history.periods(),
        )

    def _resolve_category(
        self,
        snapshot: RecordSnapshot,
        version_id: int | None,
        category: CategoryCandidates,
        *,
        include_empty: bool = False,
        history: bool = True,
    ) -> list[ComputedRecordResult]:
        """Resolve each criterion of a category, leaving out criteria without competitors.

        Without `history`, records skip reconstructing past holders, which costs more than ranking.
        """
        kind = snapshot.kind
        ids = {candidate.build_id for candidate in category.candidates}
        sources = tuple(
            source
            for source in snapshot.sources
            if source.candidate.build_id in ids and (version_id is None or version_id in source.version_ids)
        )
        families = tuple(source for source in sources if source.parameterization is not None)
        evaluation: LiveDoorRecord | None = None
        records: list[ComputedRecordResult] = []
        for criterion in record_criteria(kind):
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
                    category, version_id, self._formatter, evidence, timing_methods(kind), history=history
                )
                if record.resolution or include_empty:
                    records.append(record)
                continue
            resolution = (
                evaluation.resolution
                if query is not None and evaluation is not None
                else resolve_record(criterion, category.candidates, timing_methods(kind))
            )
            if not resolution and not include_empty:
                continue
            periods: tuple[HolderHistoryEntry, ...] = ()
            history_complete = False
            if history and evidence is not None:
                chronology = DoorHolderHistory.reconstruct(evidence.evaluation)
                periods, history_complete = chronology.periods, chronology.complete
            elif history:
                periods = reconstruct_history(criterion, timing_methods(kind), category.candidates)
                history_complete = all(candidate.completion_at is not None for candidate in category.candidates)
            records.append(
                ComputedRecordResult(
                    criterion=criterion,
                    version_id=version_id,
                    category=category,
                    title=self._formatter.format_record(criterion, category.category_text),
                    resolution=resolution,
                    history=periods,
                    history_complete=history_complete,
                    door_evidence=evidence,
                )
            )
        return records

    async def process_queue(self, *, limit: int = 20) -> QueueProcessSummary:
        """Process up to `limit` batches; publication also acknowledges each batch.

        Each batch holds one kind, and a kind is never claimed by two workers at
        once. A failed batch backs off while other kinds continue. A change
        queued during computation replaces its item's claim token, so the
        acknowledgement leaves it pending. Each batch is its own invocation, run by
        the service `attempts` opens; without `attempts`, batches run as this service.
        """
        self._actor.require_worker()
        kinds: list[BuildKind] = []
        summary = RebuildSummary()
        failures: list[Exception] = []
        for _ in range(limit):
            async with self._uow_factory() as uow:
                # A newly catalogued release queues its recompute before anything is claimed.
                await uow.record_settings.refresh_current_version()
                lease = await uow.record_queue.claim(limit=_BATCH_SIZE)
                await uow.commit()
            if lease.kind is None:
                break
            with worker_execution("record-maintenance", next(iter(lease.claim_tokens), None)) as attempt:
                service = self._attempts(attempt)
                try:
                    async with monitor_record_rebuild(lease.kind):
                        snapshot = await service._capture(lease.kind, lease)
                        record_rebuild_checkpoint("planning categories")
                        batch = await service._compute(snapshot)
                        record_rebuild_checkpoint("preparing publication")
                        async with service._uow_factory() as uow:
                            published = await uow.record_publication.publish(batch)
                            record_rebuild_checkpoint("committing publication")
                            await uow.record_queue.complete(lease)
                            await uow.commit()
                    summary += published
                except Exception as error:
                    async with service._uow_factory() as uow:
                        await uow.record_queue.fail(lease, str(error))
                        await uow.commit()
                    failures.append(error)
                    continue
                kinds.append(lease.kind)
        if failures:
            raise failures[0]
        return QueueProcessSummary(kinds=tuple(dict.fromkeys(kinds)), rebuild=summary if kinds else None)

    async def inspect(self, stored: StoredRecord) -> RecordInspection:
        """Compute one stored record in its scope from current builds, without publishing, and compare the two."""
        record_id = stored.record_id
        snapshot = await self._capture(stored.kind, RecomputeLease(kind=stored.kind, records=frozenset({record_id})))
        edition = stored.category.edition

        def compute() -> tuple[ComputedRecordResult | None, set[int]]:
            scoped = snapshot.for_edition(edition)
            scope = self.planner.scope_categories(scoped, stored.version_id, edition)
            members = scope.categories.get(stored.category)
            if members is None:
                return None, set()
            records = self._resolve_category(scoped, stored.version_id, members)
            computed = next((record for record in records if record.criterion is stored.criterion), None)
            return computed, {candidate.build_id for candidate in members.candidates}

        computed, member_ids = await anyio.to_thread.run_sync(compute, limiter=self._compute_limiter)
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

    async def queue_backstop(self) -> None:
        """Queue the scheduled full recompute of every kind that checks the affected sets."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            await uow.record_queue.request_full((BuildKind.DOOR, BuildKind.EXTENDER), target=RecomputeTarget.BACKSTOP)
            await uow.commit()

    def format_record_titles(self, category: CategoryCandidates) -> dict[RecordCriterion, FormattedTitle]:
        """Format a record name for each criterion in this category."""
        return {
            criterion: self._formatter.format_record(criterion, category.category_text)
            for criterion in record_criteria(category.identity.kind)
        }
