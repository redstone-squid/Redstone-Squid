"""Background queue processing, maintenance, and the worker process entry point."""

import asyncio
import contextlib
import logging
import math
import signal
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Literal

import anyio
from whenever import Instant, TimeDelta

from squid.bootstrap import create_worker_runtime
from squid.config import WorkerConfig, WorkerProcessConfig, load_or_exit, load_worker_process_config
from squid.core.actors import ActingContext
from squid.core.events import DomainEvent
from squid.core.events.dispatcher import DomainEventRunner
from squid.core.observability import TraceSurface, record_histogram, trace_span
from squid.core.persistence.wake_listener import PostgresWakeListener
from squid.core.schematics.infrastructure.capability import NullSchematicAnalyzer, analyzer_version, engine_installed
from squid.core.schematics.infrastructure.durable import SchematicJobRunner
from squid.core.schematics.infrastructure.worker import SchematicWorkerPool
from squid.health import ProcessHealthServer
from squid.logging_config import configure_service_worker_logging
from squid.observability import configure_observability
from squid.runtime import BackgroundTaskSupervisor, JobHandle, RuntimeJob, WorkerRuntime, start_log_capture
from squid.worker.events import (
    ApplyBuildVoteOutcomeHandler,
    compile_handlers,
    embedding_subscriptions,
    notification_subscriptions,
    vote_subscriptions,
)
from squid.worker.rendering import SchematicPreviewWorker
from squid_reactivity.topics import LocalTopicBus

logger = logging.getLogger(__name__)

type WakeSource = Literal["events", "jobs"]

_REANALYSIS_BATCH = 5
"""Stored schematics analyzed again per pass, so an upgrade spreads its work over time."""


@dataclass(frozen=True, slots=True)
class WorkerJobSpec:
    """Immutable scheduling and readiness policy for one periodic worker job."""

    name: str
    interval_seconds: float
    operation: Callable[[ActingContext], Awaitable[None]]
    critical: bool = True
    run_immediately: bool = True
    wake_on: WakeSource | None = None

    def __post_init__(self) -> None:
        if not self.name.strip() or not math.isfinite(self.interval_seconds) or self.interval_seconds <= 0:
            msg = f"Invalid worker job name or interval: {self.name!r}, {self.interval_seconds}"
            raise ValueError(msg)
        if self.wake_on not in (None, "events", "jobs"):
            msg = f"Unknown wake source {self.wake_on!r} for {self.name}"
            raise ValueError(msg)


def media_jobs(runtime: WorkerRuntime, config: WorkerConfig) -> tuple[WorkerJobSpec, ...]:
    """Bind enabled media operations, opening their services only when a job runs."""
    jobs = []
    if (images := runtime.build_media) is not None:
        jobs.extend(
            (
                WorkerJobSpec(
                    "build-image-mirrors", 5, lambda context: images(context).process_links(), critical=False
                ),
                WorkerJobSpec(
                    "retained-image-previews", 60, lambda context: images(context).process_retained(), critical=False
                ),
            )
        )
    if (runner := runtime.media_runner) is not None:
        jobs.extend(
            (
                WorkerJobSpec(
                    "media-processing",
                    config.media_job_interval_seconds,
                    lambda context: runner(context).process_batch(limit=config.media_job_concurrency),
                    wake_on="jobs",
                ),
                WorkerJobSpec(
                    "waiting-originals", 60, lambda context: runner(context).queue_originals(), critical=False
                ),
            )
        )
    return tuple(jobs)


class DatabaseWorker:
    """Run the application's background queues and periodic maintenance.

    Job specifications pair each batch processor or maintenance task with its interval. start
    registers them with BackgroundTaskSupervisor, whose task group stays open through running.
    Readiness checks that critical loops are scheduled and still running. Every job run opens
    services for that run's worker execution.
    """

    def __init__(
        self,
        runtime: WorkerRuntime,
        config: WorkerConfig,
        schematic_jobs: Callable[[ActingContext], SchematicJobRunner],
        schematic_renders: Callable[[ActingContext], SchematicPreviewWorker],
        *,
        supervisor: BackgroundTaskSupervisor | None = None,
        schematic_pool: SchematicWorkerPool | None = None,
    ) -> None:
        self._runtime = runtime
        self._open = runtime.open
        self._config = config
        self._schematic_jobs = schematic_jobs
        self._schematic_renders = schematic_renders
        self._schematic_pool = schematic_pool
        self._supervisor = supervisor or BackgroundTaskSupervisor()
        self._supervisor.capture_failures_into(lambda context: runtime.open(context).error_reports)
        self._events = DomainEventRunner(
            lambda context: runtime.open(context).events,
            "core",
            compile_handlers(
                "core",
                (
                    *notification_subscriptions(lambda context: runtime.open(context).notifications),
                    *vote_subscriptions(self._apply_vote_outcome),
                ),
            ),
        )
        self._build_embeddings = DomainEventRunner(
            lambda context: runtime.open(context).events,
            "build_embeddings",
            compile_handlers("build_embeddings", embedding_subscriptions(self._index_build_embedding)),
        )
        self._job_specs = self._build_job_specs()
        self._jobs: dict[str, JobHandle] = {}

    @asynccontextmanager
    async def running(self) -> AsyncGenerator[None]:
        """Hold the task group that owns every worker job, for the lifetime of the process."""
        async with self._supervisor.running():
            yield

    def start(self) -> None:
        """Register jobs once, inside `running()`, after runtime construction succeeds."""
        for spec in self._job_specs:
            self._jobs[spec.name] = self._supervisor.start_periodic(
                spec.operation,
                name=spec.name,
                interval=spec.interval_seconds,
                run_immediately=spec.run_immediately,
            )
        if self._runtime.event_wake_listener is not None:
            self._wake_on(self._runtime.event_wake_listener, "events")
        if self._runtime.job_wake_listener is not None:
            self._wake_on(self._runtime.job_wake_listener, "jobs")

    def _wake_on(self, listener: PostgresWakeListener, source: WakeSource) -> None:
        """Route notifications directly from the registered job specs."""
        handles = tuple(self._jobs[spec.name] for spec in self._job_specs if spec.wake_on == source)

        async def wake() -> None:
            for handle in handles:
                handle.wake()

        self._supervisor.start(listener.run(wake), name=f"{listener.channel}-listener")

    @property
    def job_specs(self) -> tuple[WorkerJobSpec, ...]:
        """Return the immutable registry used by scheduling and readiness."""
        return self._job_specs

    @property
    def supervisor(self) -> BackgroundTaskSupervisor:
        """The task group owner, so `main` can attach process-level jobs to it."""
        return self._supervisor

    def is_ready(self) -> bool:
        """Check scheduler availability independently of individual job outcomes."""
        return all(
            spec.name in self._jobs
            and not self._jobs[spec.name].scope.cancel_called
            and not self._jobs[spec.name].finished.is_set()
            for spec in self._job_specs
            if spec.critical
        )

    def _build_job_specs(self) -> tuple[WorkerJobSpec, ...]:
        event_interval = self._config.event_interval_seconds
        maintenance_interval = self._config.maintenance_interval_seconds
        jobs = [
            WorkerJobSpec("build-embeddings", event_interval, self._build_embeddings.process_batch, critical=False),
            WorkerJobSpec("core-domain-events", event_interval, self._process_events, wake_on="events"),
            WorkerJobSpec(
                "submission-schematics",
                5,
                self._process_submission_schematics,
                # Analysis waits on the independently supervised native job runner.
                critical=False,
            ),
            WorkerJobSpec(
                "schematic-reanalysis",
                maintenance_interval,
                self._reanalyze_schematics,
                critical=False,
            ),
            WorkerJobSpec(
                "schematic-jobs",
                self._config.schematic_job_interval_seconds,
                self._process_schematic_jobs,
                wake_on="jobs",
            ),
            WorkerJobSpec(
                "schematic-gpu-jobs",
                self._config.schematic_job_interval_seconds,
                self._process_schematic_gpu_jobs,
                wake_on="jobs",
            ),
            WorkerJobSpec(
                "schematic-renders",
                self._config.schematic_job_interval_seconds,
                self._process_schematic_renders,
                wake_on="jobs",
            ),
            *media_jobs(self._runtime, self._config),
            WorkerJobSpec(
                "media-storage-cleanup",
                self._config.media_cleanup_interval_seconds,
                self._cleanup_media_storage,
            ),
            WorkerJobSpec(
                "submission-finalization",
                self._config.submission_finalization_interval_seconds,
                self._process_submission_finalization,
                wake_on="jobs",
            ),
            WorkerJobSpec("unanswered-changes", 3600, self._reject_unanswered_changes, critical=False),
            WorkerJobSpec("abandoned-submissions", 60, self._withdraw_abandoned_submissions, critical=False),
            WorkerJobSpec("search-projections", event_interval, self._refresh_search),
            WorkerJobSpec("search-embeddings", event_interval, self._process_search_embeddings),
            WorkerJobSpec("record-maintenance", maintenance_interval, self._process_records),
            WorkerJobSpec(
                "record-audit",
                max(maintenance_interval, 86400),
                self._queue_record_audit,
                critical=False,
                run_immediately=False,
            ),
            WorkerJobSpec("due-votes", maintenance_interval, self._close_due_votes),
            WorkerJobSpec("stale-build-locks", max(maintenance_interval, 300), self._clean_stale_build_locks),
            WorkerJobSpec(
                "schematic-job-cleanup",
                max(maintenance_interval, 300),
                self._cleanup_schematic_jobs,
            ),
            WorkerJobSpec(
                "schematic-preview-cleanup",
                max(maintenance_interval, 300),
                self._cleanup_schematic_previews,
            ),
            WorkerJobSpec("queue-health", maintenance_interval, lambda _context: self._runtime.record_queue_health()),
        ]
        if (pool := self._schematic_pool) is not None:
            jobs.append(
                WorkerJobSpec("schematic-pool-health", maintenance_interval, lambda _context: pool.record_health())
            )
        jobs.extend(
            (
                WorkerJobSpec(
                    "notification-retention",
                    max(maintenance_interval, 3600),
                    self._cleanup_notifications,
                ),
                WorkerJobSpec(
                    "idempotency-retention",
                    max(maintenance_interval, 300),
                    self._cleanup_idempotency,
                ),
                WorkerJobSpec(
                    "edit-outcome-retention",
                    max(maintenance_interval, 300),
                    self._cleanup_edit_outcomes,
                ),
                WorkerJobSpec(
                    "submission-draft-expiry",
                    max(maintenance_interval, 300),
                    self._expire_submission_drafts,
                ),
                WorkerJobSpec(
                    "web-session-retention",
                    max(maintenance_interval, 3600),
                    self._cleanup_web_sessions,
                    critical=False,
                ),
                WorkerJobSpec("discord-usernames", 86400, self._fill_discord_usernames, critical=False),
                WorkerJobSpec(
                    "work-activity-retention",
                    max(maintenance_interval, 3600),
                    self._cleanup_work_activity,
                    critical=False,
                ),
                WorkerJobSpec(
                    "error-report-retention",
                    max(maintenance_interval, 300),
                    self._cleanup_error_reports,
                    critical=False,
                ),
                WorkerJobSpec(
                    "database-keepalive",
                    self._config.keepalive_interval_seconds,
                    lambda _context: self._runtime.keep_database_active(),
                    critical=False,
                    run_immediately=False,
                ),
            )
        )
        names: set[str] = set()
        for spec in jobs:
            if spec.name in names:
                msg = f"Duplicate worker job {spec.name!r}"
                raise ValueError(msg)
            names.add(spec.name)
        return tuple(jobs)

    async def _process_events(self, context: ActingContext) -> None:
        with trace_span("squid.worker.domain_events", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            await self._events.process_batch(context)

    # Queue polls have no span of their own: worker_execution traces each claimed job,
    # so a poll that finds nothing leaves no trace.
    async def _process_schematic_jobs(self, context: ActingContext) -> None:
        await self._schematic_jobs(context).process_batch(renders=False)

    async def _process_schematic_gpu_jobs(self, context: ActingContext) -> None:
        await self._schematic_jobs(context).process_batch(renders=True)

    async def _process_schematic_renders(self, context: ActingContext) -> None:
        await self._schematic_renders(context).process_batch()

    async def _process_submission_schematics(self, context: ActingContext) -> None:
        await self._open(context).submission_schematics.process_pending()

    async def _reanalyze_schematics(self, context: ActingContext) -> None:
        schematics = self._open(context).schematics
        if schematics.available:
            await schematics.reanalyze_outdated(analyzer_version(), limit=_REANALYSIS_BATCH)

    async def _apply_vote_outcome(self, event: DomainEvent, context: ActingContext) -> None:
        application = self._open(context)
        await ApplyBuildVoteOutcomeHandler(application.votes, application.builds).handle(event)

    async def _index_build_embedding(self, event: DomainEvent, context: ActingContext) -> None:
        await self._open(context).embeddings.handle(event)

    async def _cleanup_media_storage(self, context: ActingContext) -> None:
        with trace_span("squid.worker.media_storage_cleanup", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            await self._open(context).media_cleanup.process_batch()

    async def _reject_unanswered_changes(self, context: ActingContext) -> None:
        application = self._open(context)
        days = (await application.settings.get_runtime()).changes_response_days
        await application.submission_reviews.reject_unanswered(before=Instant.now() - TimeDelta(hours=24 * days))

    async def _withdraw_abandoned_submissions(self, context: ActingContext) -> None:
        await self._open(context).submission_reviews.withdraw_abandoned()

    async def _process_submission_finalization(self, context: ActingContext) -> None:
        await self._open(context).submission_finalization.process_batch()

    async def _refresh_search(self, context: ActingContext) -> None:
        with trace_span("squid.worker.search_projection", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            succeeded, failed = await self._open(context).refresh_search_index()
        if failed:
            logger.warning(
                "Search projection batch completed with failures",
                extra={"squid.queue.succeeded": succeeded, "squid.queue.failed": failed},
            )

    async def _process_search_embeddings(self, context: ActingContext) -> None:
        with trace_span("squid.worker.search_embeddings", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            succeeded, failed = await self._open(context).search_embeddings.process_batch()
        if failed:
            logger.warning(
                "Search embedding batch completed with failures",
                extra={"squid.queue.succeeded": succeeded, "squid.queue.failed": failed},
            )

    async def _process_records(self, context: ActingContext) -> None:
        with trace_span("squid.worker.record_maintenance", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            await self._open(context).records.process_queue()

    async def _queue_record_audit(self, context: ActingContext) -> None:
        await self._open(context).records.queue_audit()

    async def _close_due_votes(self, context: ActingContext) -> None:
        with trace_span("squid.worker.close_due_votes", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            now = Instant.now()
            application = self._open(context)
            recounter = application.ballot_recounter
            snapshots = await application.votes.close_due(
                now, recount=None if recounter is None else recounter.count_cards
            )
        for snapshot in snapshots:
            if snapshot.poll is not None:
                record_histogram(
                    "squid.vote.close.lag",
                    max((now - snapshot.poll.deadline).total("seconds"), 0.0),
                    attributes={"squid.vote.kind": snapshot.kind},
                )

    async def _clean_stale_build_locks(self, context: ActingContext) -> None:
        with trace_span("squid.worker.stale_build_locks", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            await self._open(context).builds.clean_stale_locks()

    async def _cleanup_schematic_jobs(self, context: ActingContext) -> None:
        with trace_span("squid.worker.schematic_job_cleanup", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            await self._schematic_jobs(context).cleanup()

    async def _cleanup_schematic_previews(self, context: ActingContext) -> None:
        with trace_span("squid.worker.schematic_preview_cleanup", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            await self._schematic_renders(context).cleanup()

    async def _cleanup_notifications(self, context: ActingContext) -> None:
        with trace_span("squid.worker.notification_retention", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            await self._open(context).notifications.cleanup()

    async def _cleanup_idempotency(self, context: ActingContext) -> None:
        with trace_span("squid.worker.idempotency_retention", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            deleted = await self._open(context).purge_idempotency()
        if deleted:
            logger.info(
                "Expired idempotency requests removed",
                extra={"squid.idempotency.deleted": deleted},
            )

    async def _cleanup_edit_outcomes(self, context: ActingContext) -> None:
        with trace_span("squid.worker.edit_outcome_retention", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            deleted = await self._open(context).purge_edit_outcomes()
        if deleted:
            logger.info("Expired edit outcomes removed", extra={"squid.edits.deleted": deleted})

    async def _expire_submission_drafts(self, context: ActingContext) -> None:
        with trace_span("squid.worker.submission_draft_expiry", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            application = self._open(context)
            expired = await application.submission_drafts.expire_due()
            await application.submission_schematics.cleanup()
            await application.submission_inference.cleanup()
        if expired:
            logger.info(
                "Expired inactive submission drafts",
                extra={"squid.submissions.drafts_expired": expired},
            )

    async def _cleanup_work_activity(self, context: ActingContext) -> None:
        with trace_span("squid.worker.work_activity_retention", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            deleted = await self._open(context).purge_work_activity()
        if deleted:
            logger.info("Expired work activity removed", extra={"squid.work_activity.deleted": deleted})

    async def _cleanup_web_sessions(self, context: ActingContext) -> None:
        with trace_span("squid.worker.web_session_retention", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            deleted = await self._open(context).purge_web_sessions()
        if deleted:
            logger.info("Ended web sessions removed", extra={"squid.web_sessions.deleted": deleted})

    async def _fill_discord_usernames(self, context: ActingContext) -> None:
        with trace_span("squid.worker.discord_usernames", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            named = await self._open(context).fill_discord_usernames()
        if named:
            logger.info("Discord usernames recorded", extra={"squid.accounts.usernames_recorded": named})

    async def _cleanup_error_reports(self, context: ActingContext) -> None:
        with trace_span("squid.worker.error_report_retention", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            deleted = await self._open(context).error_reports.purge_expired()
        if deleted:
            logger.info(
                "Expired error reports removed",
                extra={"squid.diagnostics.deleted": deleted},
            )


async def _run_worker(config: WorkerProcessConfig, *, stop_event: asyncio.Event | None = None) -> None:
    """Run the configured worker until a signal or caller-owned stop event fires."""
    stop = stop_event or asyncio.Event()
    loop = asyncio.get_running_loop()
    if stop_event is None:
        for process_signal in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(process_signal, stop.set)

    async with create_worker_runtime(config.runtime) as runtime, AsyncExitStack() as resources:
        schematic_config = config.runtime.schematics
        if schematic_config.enabled and engine_installed():
            # `running()` owns the workers' stderr pumps, and an anyio task group can only
            # be exited by the task that entered it -- this one.
            pool = SchematicWorkerPool(schematic_config)
            native_analyzer = await resources.enter_async_context(pool.running())
        else:
            native_analyzer = NullSchematicAnalyzer("The worker does not have the schematic engine installed.")
            resources.push_async_callback(native_analyzer.aclose)
        # The worker subscribes to nothing, so its bus stays empty and the bridge is
        # purely an outbound path: a finished render tells the bot's panels to repaint.
        topic_bridge = (
            await runtime.open_topic_bridge(LocalTopicBus()) if runtime.open_topic_bridge is not None else None
        )
        if topic_bridge is not None:
            topic_pool = topic_bridge.pool
            resources.callback(topic_pool.terminate)

            @resources.push_async_callback
            async def close_topic_pool() -> None:
                with anyio.move_on_after(3.0, shield=True):
                    await topic_pool.close()

        render_base_url = schematic_config.render_public_base_url

        def schematic_jobs(context: ActingContext) -> SchematicJobRunner:
            application = runtime.open(context)
            return SchematicJobRunner(
                application.schematic_jobs,
                application.artifacts,
                native_analyzer,
                schematic_config,
                attempts=schematic_jobs,
                actor=context.effective,
            )

        def schematic_renders(context: ActingContext) -> SchematicPreviewWorker:
            application = runtime.open(context)
            return SchematicPreviewWorker(
                application.schematic_renders,
                application.schematics.previews,
                application.artifacts,
                str(render_base_url) if render_base_url is not None else None,
                enabled=schematic_config.render_enabled,
                topics=topic_bridge,
                attempts=schematic_renders,
                actor=context.effective,
            )

        worker = DatabaseWorker(
            runtime,
            config.worker,
            schematic_jobs,
            schematic_renders,
            schematic_pool=native_analyzer if isinstance(native_analyzer, SchematicWorkerPool) else None,
        )

        async def worker_ready() -> bool:
            await runtime.ready()
            return worker.is_ready()

        # The supervisor's task group must be entered and exited by the same
        # task, so this context spans startup, signal waiting, and shutdown.
        async with worker.running():
            worker.start()
            if topic_bridge is not None:
                worker.supervisor.start(topic_bridge.run(), name=RuntimeJob.TOPIC_BRIDGE)
            start_log_capture(
                worker.supervisor,
                lambda context: runtime.open(context).error_reports,
                enabled=config.diagnostics.capture_logged_errors,
                capacity=config.diagnostics.log_capture_queue,
            )
            async with ProcessHealthServer(worker_ready, port=config.worker.health_port):
                await stop.wait()


async def main(process_config: WorkerProcessConfig | None = None, *, stop_event: asyncio.Event | None = None) -> None:
    """Run the worker with process-owned logging and telemetry."""
    resolved_config = process_config or load_or_exit(load_worker_process_config)
    configure_service_worker_logging(resolved_config.logging, dev_mode=resolved_config.development_mode)
    observability = configure_observability(resolved_config.observability, service_name="worker")
    try:
        await _run_worker(resolved_config, stop_event=stop_event)
    finally:
        observability.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
