"""Recompute and publish records from approved builds."""

import gc
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime

import anyio

from squid.core.actors import ActingContext, Actor
from squid.core.builds.domain.models import BuildKind
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.computation.affected import unheld_groups
from squid.core.records.application.computation.batch import ComputationBatch, QueueProcessSummary, RebuildSummary
from squid.core.records.application.computation.brackets import EditionBuilds
from squid.core.records.application.computation.calculator import RecordCalculator
from squid.core.records.application.computation.progress import monitor_record_rebuild, record_rebuild_checkpoint
from squid.core.records.application.computation.release_history import ReleaseHistory
from squid.core.records.application.computation.results import (
    ComputedRecordResult,
)
from squid.core.records.application.computation.snapshots import PriorPublication, RecordSnapshot
from squid.core.records.application.doors.spans import SpanAnalyses, compute_multi_size_records
from squid.core.records.application.inspection import RecordInspection
from squid.core.records.application.ports import (
    RecomputeLease,
    RecordUnitOfWork,
    StoredRecord,
)
from squid.core.records.application.preview import PreviewRecord, RecordKey, preview_record
from squid.core.records.domain import RecordCriterion, TitleFormatter
from squid.core.records.domain.categories import CategoryIdentity, ScopedCategory
from squid.core.records.domain.models import RECORD_KINDS, RecomputeTarget, RecordRelease
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.domain import Edition
from squid.core.worker_context import worker_execution

_BATCH_SIZE = 200
"""How many queued items of one kind a worker claims and publishes together."""


class RecordComputationService(RecordCalculator):
    """Compare approved builds and publish the records a change affects.

    Categories group builds by features such as door size and restrictions.
    Within each category, the record criterion selects the comparison: first,
    fastest, smallest, or a combination. An all-time scope considers every
    approved candidate; a current scope considers those supporting the pinned
    Minecraft version. A record without competitors has no result: it retires,
    and comes back if a competitor appears.

    Work arrives through the recompute queue, one batch of one kind at a time.
    A batch captures the kind's candidates, works out which categories its
    changes can affect (see `ScopeChanges.affected`), recomputes those, and
    publishes them in one transaction. A full batch recomputes every category;
    it runs after rules, version pin and tag changes, and as an audit that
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
        span_analyses: SpanAnalyses | None = None,
        actor: Actor,
    ) -> None:
        """`span_analyses` carries comparisons over between services that share `compute_limiter`."""
        self._actor = actor
        self._attempts = attempts or (lambda _attempt: self)
        self._uow_factory = uow_factory
        super().__init__(formatter, category_limit)
        self._compute_limiter = compute_limiter
        self._span_analyses = span_analyses or SpanAnalyses()

    async def rebuild(self, *, kinds: Sequence[BuildKind] = RECORD_KINDS) -> RebuildSummary:
        """Recompute and publish every record of `kinds`, without reporting drift."""
        summary = RebuildSummary()
        for kind in kinds:
            snapshot = await self.capture_snapshot(kind, None)
            batch = await self._compute(snapshot)
            async with self._uow_factory() as uow:
                summary += await uow.record_publication.publish(batch)
                await uow.commit()
        return summary

    async def capture_snapshot(self, kind: BuildKind, lease: RecomputeLease | None = None) -> RecordSnapshot:
        """Read one consistent view of a kind's inputs; without a lease, prepare a full batch."""
        full = lease is None or lease.full
        builds = frozenset() if lease is None else lease.builds
        async with self._uow_factory() as uow:
            await uow.record_candidates.begin_computation()
            revision = await uow.record_settings.active_rules_revision_id()
            publication = uow.record_publication
            releases = await publication.catalogue_releases(kind)
            sources = tuple(await uow.record_candidates.list_confirmed(kind))
            groups = () if full else await publication.live_groups(kind)
            prior = PriorPublication(
                live=await publication.live_categories(kind, None if full else unheld_groups(groups, sources)),
                live_groups=groups,
                memberships=await publication.memberships(kind, builds),
            )
            snapshot = RecordSnapshot(
                rules_revision_id=revision,
                kind=kind,
                version_ids=(None, *releases),
                release_names=releases,
                java_pin=await uow.record_settings.active_current_version_id(),
                bedrock_version_ids=await uow.record_candidates.bedrock_version_ids(),
                bedrock_pin=await uow.record_settings.active_current_version_id("Bedrock"),
                sources=sources,
                requested=tuple(await uow.record_publication.list_requested_categories(kind)),
                captured_at=datetime.now(UTC),
                input_generation=await uow.record_publication.input_generation(kind),
                full=full,
                changed_builds=builds,
                targets=await uow.record_publication.record_categories(lease.records)
                if lease is not None
                else frozenset(),
                prior=prior,
                expected_builds=await uow.record_queue.pending_builds(kind)
                if lease is not None and lease.audit
                else None,
            )
            await uow.commit()
        return snapshot

    async def _compute(self, snapshot: RecordSnapshot) -> ComputationBatch:
        """Run `compute_snapshot` in a worker thread, one computation at a time, with garbage collection paused."""

        def compute() -> ComputationBatch:
            # A batch allocates millions of objects that live until it ends and almost
            # never form cycles. Full collections rescanning them took most of a batch.
            enabled = gc.isenabled()
            gc.disable()
            try:
                return self.compute_snapshot(snapshot)
            finally:
                if enabled:
                    gc.enable()

        # Non-abandoning cancellation keeps the capacity token until arithmetic
        # finishes, so repeated cancelled requests cannot spawn unbounded work.
        return await anyio.to_thread.run_sync(compute, limiter=self._compute_limiter)

    async def preview(
        self,
        snapshot: RecordSnapshot,
        proposed: CandidateBuild,
        releases: Mapping[int, RecordRelease],
        *,
        other: CandidateBuild | None = None,
    ) -> tuple[tuple[RecordKey, PreviewRecord], ...]:
        """Resolve categories twice, before and after replacing the proposed build.

        `releases` names each version the snapshot ranks. Rows come with their title's
        key and no `record_id`. A category with the same competitors as a broader one is left out,
        unless only one of `proposed` and `other`, the build on the far side of an edit, enters it.
        """

        def compare_edition(snapshot: RecordSnapshot, edition: Edition) -> tuple[tuple[RecordKey, PreviewRecord], ...]:
            if edition not in proposed.editions:
                return ()
            build_id = proposed.candidate.build_id
            competitors = (source for source in snapshot.sources if source.candidate.build_id != build_id)
            after = replace(snapshot, sources=(*competitors, proposed.for_edition(edition)))
            opposite = other.for_edition(edition) if other is not None and edition in other.editions else None
            rows: list[tuple[RecordKey, PreviewRecord]] = []
            pools = [EditionBuilds(s.sources, edition, s.requested) for s in (snapshot, after)]
            for version in snapshot.version_ids:
                before, pool = (builds.scope(version) for builds in pools)
                for key, category in self.planner.build_categories(
                    pool, build_id, decisive=True, other=opposite
                ).items():
                    previous = self.planner.category(before, key)
                    existing = (
                        {
                            record.criterion: record
                            for record in self.resolve_category(snapshot, version, previous, history=False)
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
                        for record in self.resolve_category(after, version, category, include_empty=True, history=False)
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

        def compare() -> tuple[tuple[RecordKey, PreviewRecord], ...]:
            return (
                *compare_edition(snapshot.for_edition("Java"), "Java"),
                *compare_edition(snapshot.for_edition("Bedrock"), "Bedrock"),
            )

        return await anyio.to_thread.run_sync(compare, limiter=self._compute_limiter)

    async def results(
        self, snapshot: RecordSnapshot, candidate: CandidateBuild, releases: Mapping[int, RecordRelease]
    ) -> tuple[tuple[RecordKey, PreviewRecord], ...]:
        """Resolve the approved build against the other approved builds."""

        def compute() -> tuple[tuple[RecordKey, PreviewRecord], ...]:
            rows: list[tuple[RecordKey, PreviewRecord]] = []
            build_id = candidate.candidate.build_id
            for edition in sorted(candidate.editions):
                scoped = snapshot.for_edition(edition)
                builds = EditionBuilds(scoped.sources, edition, scoped.requested)
                for version in scoped.version_ids:
                    pool = builds.scope(version)
                    for key, category in self.planner.build_categories(pool, build_id).items():
                        for record in self.resolve_category(
                            scoped, version, category, include_empty=True, history=False
                        ):
                            result = preview_record(
                                record,
                                record,
                                build_id,
                                None,
                                release=releases.get(version) if version is not None else None,
                            )
                            rows.append(((key, record.criterion), result))
            return tuple(sorted(rows, key=lambda row: (row[1].edition, row[1].catalogue_name.inline, row[1].criterion)))

        return await anyio.to_thread.run_sync(compute, limiter=self._compute_limiter)

    def compute_snapshot(self, snapshot: RecordSnapshot) -> ComputationBatch:
        """Calculate a batch using only detached in-memory inputs.

        Each distinct set of competitors is ranked once. Its results are published under every
        version scope they compete in and merged into the release history.
        """
        editions: tuple[Edition, ...] = ("Java", "Bedrock")
        plans = tuple(self.planner.plan(snapshot, edition) for edition in editions)
        records: list[ComputedRecordResult] = []
        titles: dict[tuple[CategoryIdentity, RecordCriterion], ComputedRecordResult] = {}
        history = ReleaseHistory()
        affected: set[ScopedCategory] = set(snapshot.prior.live) if snapshot.full else set()
        expected: set[ScopedCategory] = set()
        for plan in plans:
            ranked: set[CategoryIdentity] = set()
            for release_groups, key, outcomes in self.rank(plan):
                ranked.add(key)
                releases = frozenset[int]().union(*(group.releases or () for group in release_groups))
                for record in outcomes:
                    if any(group.releases is None for group in release_groups):
                        history.add(None, record)
                    if releases:
                        history.add(releases, record)
                    titles.setdefault((key, record.criterion), record)
                    records.extend(record.at_version(v) for group in release_groups for v in group.scopes)
            keys = plan.keys if plan.keys is not None else ranked | {key for _, key in plan.snapshot.prior.live}
            affected.update((version, key) for version in plan.scopes for key in keys)
            expected.update((version, key) for version in plan.scopes for key in plan.expected_keys or ())
        if any(plan.multi_size_scopes for plan in plans):
            self._span_analyses.start_batch()
        record_rebuild_checkpoint("assembling release history")
        return ComputationBatch(
            rules_revision_id=snapshot.rules_revision_id,
            kind=snapshot.kind,
            input_generation=snapshot.input_generation,
            affected_categories=frozenset(affected),
            records=tuple(records),
            expected_changes=frozenset(expected) if snapshot.expected_builds is not None else None,
            full=snapshot.full,
            multi_size_records=tuple(
                record
                for plan in plans
                for version_id in plan.multi_size_scopes
                for record in compute_multi_size_records(
                    plan.builds.scope(version_id),
                    version_id,
                    self._span_analyses,
                    category_limit=self.planner.category_limit,
                    formatter=self._formatter,
                )
            )
            if any(plan.multi_size_scopes for plan in plans)
            else None,
            release_periods=history.periods(),
            titles=tuple(titles.values()),
        )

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
                # New rules and newly catalogued releases queue their recomputes before anything is claimed.
                await uow.record_settings.active_rules_revision_id()
                await uow.record_settings.refresh_current_version()
                lease = await uow.record_queue.claim(limit=_BATCH_SIZE)
                await uow.commit()
            if lease.kind is None:
                break
            with worker_execution("record-maintenance", next(iter(lease.claim_tokens), None)) as attempt:
                service = self._attempts(attempt)
                try:
                    async with monitor_record_rebuild(lease.kind):
                        snapshot = await service.capture_snapshot(lease.kind, lease)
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
        snapshot = await self.capture_snapshot(
            stored.kind, RecomputeLease(kind=stored.kind, records=frozenset({record_id}))
        )
        edition = stored.category.edition

        def compute() -> tuple[ComputedRecordResult | None, set[int]]:
            scoped = snapshot.for_edition(edition)
            pool = EditionBuilds(scoped.sources, edition, scoped.requested).scope(stored.version_id)
            members = pool.find(stored.category, max_size=self.planner.category_limit)
            if members is None:
                return None, set()
            category = self.planner.make_category(members, requested=False)
            records = self.resolve_category(scoped, stored.version_id, category)
            computed = next((record for record in records if record.criterion is stored.criterion), None)
            return computed, {build.candidate.build_id for build in members.builds}

        computed, member_ids = await anyio.to_thread.run_sync(compute, limiter=self._compute_limiter)
        return RecordInspection(
            record_id=record_id,
            catalogue_name=stored.catalogue_name,
            published_holder_ids=stored.holder_build_ids,
            computed_holder_ids=computed.ranking.holder_ids if computed is not None else (),
            published_gaps=stored.gaps,
            published_frontier=stored.frontier,
            computed_frontier=computed.frontier if computed else None,
            computed_gaps=computed.ranking.gaps if computed is not None else (),
            members_gained=tuple(sorted(member_ids - set(stored.member_build_ids))),
            members_lost=tuple(sorted(set(stored.member_build_ids) - member_ids)),
        )

    async def queue_audit(self) -> None:
        """Queue the scheduled full recompute of every kind that checks the affected sets."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            await uow.record_queue.request_full(RECORD_KINDS, target=RecomputeTarget.AUDIT)
            await uow.commit()
