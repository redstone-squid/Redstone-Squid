"""Capture immutable inputs, compute outside transactions, and publish complete ranges."""

import logging
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime

import anyio

from squid.core.actors import ActingContext, Actor
from squid.core.door_ranges.application.analysis import DoorRangeQuery, DoorRangeResult
from squid.core.door_ranges.application.points import (
    PublishedDoorPoint,
)
from squid.core.door_ranges.application.ports import DoorRangeAnalyzer, RangeListFilters, RangePublicationUnitOfWork
from squid.core.door_ranges.application.snapshots import RangePublication, RangeRegistration, RangeSnapshotDocument
from squid.core.errors import ServiceUnavailableError
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import RECORD_ENTRY_REBUILD
from squid.core.records.application.doors.lines import DoorSource
from squid.core.records.application.metrics import RecordHolderSummary
from squid.core.records.application.ports import PublicBuildSummaryReader
from squid.core.records.domain.regions.widths import DEFAULT_REGION_LIMITS, RegionAnalysisStatus
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.domain import Edition
from squid.core.worker_context import worker_execution

logger = logging.getLogger(__name__)

_TRIM_BATCH = 100


class RangePublicationService:
    """Analyze door width ranges live, and publish registered queries.

    Registration opts a query into door recomputation. Each attempt reserves its
    generation before reading candidates, saves its snapshot before arithmetic,
    and activates only if no newer attempt has been reserved. Failed analyses
    remain inspectable while readers retain the previous exact result. Each query
    keeps its active run and the `KEPT_INACTIVE_RUNS` most recent others.

    Results name their tags and version and summarize their public holders. The process
    shares `publishing`, which serializes publication, and `live_lookups`, which bounds live analyses.
    """

    def __init__(
        self,
        permissions: PermissionService,
        *,
        uow_factory: UnitOfWorkFactory[RangePublicationUnitOfWork],
        analyzer: DoorRangeAnalyzer,
        builds: PublicBuildSummaryReader,
        publishing: anyio.CapacityLimiter,
        live_lookups: anyio.CapacityLimiter,
        attempts: Callable[[ActingContext], RangePublicationService] | None = None,
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._attempts = attempts or (lambda _attempt: self)
        self._permissions = permissions
        self._uow_factory = uow_factory
        self._analyzer = analyzer
        self._builds = builds
        self._publishing = publishing
        self._live_lookups = live_lookups

    async def lookup(self, request: DoorRangeQuery) -> DoorRangeResult:
        """Analyze live smallest-record widths without publishing or storing regions.

        Admission covers database loading and analysis. The worker receives
        immutable facts after the read-only transaction closes. Saturation fails
        immediately; requests do not queue with loaded candidate documents.
        """
        try:
            self._live_lookups.acquire_nowait()
        except anyio.WouldBlock as error:
            raise ServiceUnavailableError(context={"reason": "range_capacity"}) from error
        try:
            if request.follow_current_version:
                async with self._uow_factory() as uow:
                    version_id = await uow.record_settings.active_current_version_id(request.edition)
                if version_id is None:
                    raise ServiceUnavailableError(context={"reason": "current_version_unset"})
                request = request.model_copy(update={"version_id": version_id, "follow_current_version": False})
            async with self._uow_factory() as uow:
                sources = tuple(
                    await uow.record_candidates.list_for_door_widths(
                        request.height,
                        request.depth,
                        request.orientation,
                        request.version_id,
                        edition=request.edition,
                        minimum=request.minimum,
                        maximum=request.maximum,
                    )
                )
            result = await self._analyzer.analyze(request.matching_sources(sources, request.version_id), request)
        finally:
            self._live_lookups.release()
        holder_ids = (id for region in result.analysis.regions for id in region.resolution.holder_ids)
        async with self._uow_factory() as uow:
            (labels,) = await uow.door_ranges.labels(((request, request.version_id),))
        return DoorRangeResult(
            request,
            datetime.now(UTC),
            result.analysis,
            result.configurations,
            labels=labels,
            holders=await self._holders(tuple(dict.fromkeys(holder_ids))),
        )

    async def list_page(
        self, filters: RangeListFilters, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20
    ) -> Page[RangeRegistration]:
        """Return registered queries newest first, with their labels."""
        async with self._uow_factory() as uow:
            page = await uow.door_ranges.list_registrations(filters, selector=selector, page_size=page_size)
            # Following the pin names the version it currently resolves to.
            editions: set[Edition] = {item.query.edition for item in page.items if item.query.follow_current_version}
            pins = {edition: await uow.record_settings.active_current_version_id(edition) for edition in editions}
            labels = await uow.door_ranges.labels(
                tuple(
                    (
                        item.query,
                        pins[item.query.edition] if item.query.follow_current_version else item.query.version_id,
                    )
                    for item in page.items
                )
            )
        items = tuple(replace(item, labels=label) for item, label in zip(page.items, labels, strict=True))
        return Page(items, page.total, page.next, page.prev)

    async def _holders(self, build_ids: Sequence[int]) -> tuple[RecordHolderSummary, ...]:
        builds = await self._builds.get_public_summaries(build_ids, include_holding=False) if build_ids else ()
        return tuple(RecordHolderSummary.from_build(build) for build in builds)

    async def register(self, query: DoorRangeQuery) -> int:
        """Register a query and queue its initial computation; duplicates reuse its ID."""
        await self._permissions.require(self._actor, RECORD_ENTRY_REBUILD)
        async with self._uow_factory() as uow:
            query_id = await uow.door_ranges.register(query)
            await uow.commit()
        return query_id

    async def request_refresh(self, query_id: int) -> bool:
        """Queue existing registered ranges without running arithmetic in the request."""
        await self._permissions.require(self._actor, RECORD_ENTRY_REBUILD)
        async with self._uow_factory() as uow:
            found = await uow.door_ranges.request_refresh(query_id)
            await uow.commit()
        return found

    async def get(self, query_id: int) -> RangePublication | None:
        """Read publication metadata and saved results without consulting live builds."""
        async with self._uow_factory() as uow:
            publication = await uow.door_ranges.get(query_id)
            if publication is None:
                return None
            (labels,) = await uow.door_ranges.labels(((publication.query, publication.version_id),))
        holders = await self._holders(publication.holder_ids)
        return replace(publication, labels=labels, holders=holders)

    async def get_point(self, query_id: int, width: int) -> PublishedDoorPoint | None:
        """Select the published region covering width without reading live builds."""
        publication = await self.get(query_id)
        return None if publication is None else PublishedDoorPoint.from_publication(publication, width)

    async def process_queue(self, *, limit: int = 20) -> tuple[int, int]:
        """Attempt due ranges independently, retaining failed work for retry, then trim old runs.

        Each refresh is its own invocation, run by the service `attempts` opens.
        """
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            await uow.record_settings.active_rules_revision_id()
            await uow.commit()
        succeeded = failed = 0
        for _ in range(limit):
            async with self._uow_factory() as uow:
                claim = await uow.door_ranges.claim_refresh()
                await uow.commit()
            if claim is None:
                break
            with worker_execution("record-ranges", claim.token) as attempt:
                service = self._attempts(attempt)
                error: str | None = None
                try:
                    publication = await service.publish(claim.query)
                    latest = publication.latest
                    if latest is None or latest.error is not None:
                        error = latest.error if latest is not None else "missing_attempt"
                    elif latest.result is None or latest.result.analysis.status is not RegionAnalysisStatus.EXACT:
                        error = "inexact_analysis" if latest.result is None else latest.result.analysis.status.value
                except Exception as exc:
                    logger.exception("Range query %s failed to refresh", claim.query_id)
                    error = type(exc).__name__
                async with service._uow_factory() as uow:
                    if error is None:
                        await uow.door_ranges.complete_refresh(claim)
                        succeeded += 1
                    else:
                        await uow.door_ranges.fail_refresh(claim, error)
                        failed += 1
                    await uow.commit()
        await self._trim_history()
        return succeeded, failed

    async def _trim_history(self) -> None:
        """Remove runs past the kept history, committing each batch so no delete holds locks for long."""
        removed = _TRIM_BATCH
        while removed == _TRIM_BATCH:
            async with self._uow_factory() as uow:
                removed = await uow.door_ranges.trim_history(limit=_TRIM_BATCH)
                await uow.commit()

    async def publish(self, query: DoorRangeQuery) -> RangePublication:
        """Capture and compute a fresh attempt, returning active and latest outcomes.

        An attempt that fails on the same inputs as the failure before it is not kept. The queue
        retries a failing query every hour, which would push every other run out of the history.
        """
        async with self._publishing:
            async with self._uow_factory() as uow:
                revision = await uow.record_settings.active_rules_revision_id()
                query_id = await uow.door_ranges.register(query)
                version_id = (
                    await uow.record_settings.active_current_version_id(query.edition)
                    if query.follow_current_version
                    else query.version_id
                )
                attempt = await uow.door_ranges.begin(query_id, revision)
                await uow.commit()
            repeats_failure = False
            try:
                if query.follow_current_version and version_id is None:
                    await self._fail(attempt.id, "current_version_unset")
                    return await self._published(query_id)
                async with self._uow_factory() as uow:
                    sources = await uow.record_candidates.list_for_door_widths(
                        query.height,
                        query.depth,
                        query.orientation,
                        version_id,
                        edition=query.edition,
                        minimum=query.minimum,
                        maximum=query.maximum,
                    )
                    captured_at = datetime.now(UTC)
                candidates = query.matching_sources(sources, version_id)
                if len(candidates) > DEFAULT_REGION_LIMITS.candidates:
                    # The analyzer would reject these inputs, so do not save a large
                    # snapshot that can never produce a result.
                    await self._fail(attempt.id, "too_many_sources")
                    return await self._published(query_id)
                snapshot = RangeSnapshotDocument(
                    query=query,
                    sources=tuple(DoorSource.from_candidate(s) for s in candidates),
                    captured_at=captured_at,
                    resolved_version_id=version_id,
                )
                async with self._uow_factory() as uow:
                    saved = await uow.door_ranges.failed_inputs(attempt)
                    repeats_failure = saved is not None and saved.semantic_digest() == snapshot.semantic_digest()
                    if not repeats_failure:
                        await uow.door_ranges.save_snapshot(attempt.id, snapshot)
                        await uow.commit()
                # Decode the saved document so arithmetic uses exactly the persisted
                # representation, including its schema's date and numeric semantics.
                if not repeats_failure:
                    async with self._uow_factory() as uow:
                        saved = await uow.door_ranges.get_snapshot(attempt.id)
                assert saved is not None
                result = await self._analyzer.analyze(tuple(s.to_candidate() for s in saved.sources), saved.query)
                async with self._uow_factory() as uow:
                    if not repeats_failure:
                        await uow.door_ranges.finish(attempt.id, result)
                    elif result.analysis.status is RegionAnalysisStatus.EXACT:
                        await uow.door_ranges.save_snapshot(attempt.id, snapshot)
                        await uow.door_ranges.finish(attempt.id, result)
                    else:
                        await uow.door_ranges.discard(attempt.id)
                    await uow.commit()
            except anyio.get_cancelled_exc_class():
                await self._fail(attempt.id, "cancelled", discard=repeats_failure)
                raise
            except Exception as error:
                await self._fail(attempt.id, type(error).__name__, discard=repeats_failure)
                raise
        return await self._published(query_id)

    async def _published(self, query_id: int) -> RangePublication:
        publication = await self.get(query_id)
        assert publication is not None
        return publication

    async def _fail(self, run_id: int, reason: str, *, discard: bool = False) -> None:
        # Preserve the original failure even if the database is unavailable.
        # A process kill can still leave an unfinished attempt; the queue lease
        # will expire and the next worker reserves a new generation.
        with anyio.move_on_after(5, shield=True), suppress(Exception):
            async with self._uow_factory() as uow:
                if discard:
                    await uow.door_ranges.discard(run_id)
                else:
                    await uow.door_ranges.fail(run_id, reason)
                await uow.commit()
