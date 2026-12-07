"""Background queue processing, maintenance, and the worker process entry point."""

import asyncio
import contextlib
import logging
import signal
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

import anyio
from whenever import Instant

from squid.bootstrap import create_worker_runtime
from squid.config import WorkerConfig, WorkerProcessConfig, load_or_exit, load_worker_process_config
from squid.core.actors import ActingContext
from squid.core.events import DomainEvent
from squid.core.events.dispatcher import DomainEventRunner
from squid.core.events.infrastructure.listener import DomainEventWakeListener
from squid.core.observability import TraceSurface, record_histogram, trace_span
from squid.core.persistence.wake_listener import PostgresWakeListener
from squid.core.schematics.infrastructure.capability import NullSchematicAnalyzer, engine_installed
from squid.core.schematics.infrastructure.durable import SchematicJobRunner
from squid.core.schematics.infrastructure.worker import SchematicWorkerPool
from squid.health import ProcessHealthServer
from squid.logging_config import configure_service_worker_logging
from squid.observability import configure_observability
from squid.runtime import BackgroundTaskSupervisor, JobHandle, RuntimeJob, WorkerApplication, start_log_capture
from squid.worker.events import (
    ApplyBuildVoteOutcomeHandler,
    MaterializeNotificationHandler,
)
from squid.worker.rendering import SchematicPreviewWorker
from squid_reactivity import LocalTopicBus

logger = logging.getLogger(__name__)

QUEUED_JOBS = ("schematic-jobs", "schematic-renders", "media-processing", "submission-finalization")
"""Jobs woken by `WORKER_JOBS_CHANNEL`; their polls are only a backstop for missed notifications."""


@dataclass(frozen=True, slots=True)
class WorkerJobSpec:
    """Immutable scheduling and readiness policy for one periodic worker job."""

    name: str
    interval_seconds: float
    critical: bool
    operation: Callable[[ActingContext], Awaitable[None]]
    run_immediately: bool = True


class DatabaseWorker:
    """Run the application's background queues and periodic maintenance.

    Job specifications pair each batch processor or maintenance task with its interval. start
    registers them with BackgroundTaskSupervisor, whose task group stays open through running.
    Readiness checks that critical loops are scheduled and still running. Every job run opens
    its own application through `open`, acting as that run's worker execution.
    """

    def __init__(
        self,
        open: Callable[[ActingContext], WorkerApplication],
        keep_database_active: Callable[[], Awaitable[None]],
        config: WorkerConfig,
        schematic_jobs: Callable[[ActingContext], SchematicJobRunner],
        schematic_renders: Callable[[ActingContext], SchematicPreviewWorker],
        *,
        event_wake_listener: DomainEventWakeListener | None = None,
        job_wake_listener: PostgresWakeListener | None = None,
        supervisor: BackgroundTaskSupervisor | None = None,
        schematic_pool: SchematicWorkerPool | None = None,
    ) -> None:
        self._open = open
        self._keep_database_active = keep_database_active
        self._config = config
        self._schematic_jobs = schematic_jobs
        self._schematic_renders = schematic_renders
        self._event_wake_listener = event_wake_listener
        self._job_wake_listener = job_wake_listener
        self._schematic_pool = schematic_pool
        self._supervisor = supervisor or BackgroundTaskSupervisor()
        self._supervisor.capture_failures_into(lambda context: open(context).error_reports)
        self._events = DomainEventRunner(
            lambda context: open(context).events,
            "core",
            {
                "build.submitted": (self._materialize_notification,),
                "build.confirmed": (self._materialize_notification,),
                "build.denied": (self._materialize_notification,),
                "record_run.published": (self._materialize_notification,),
                "submission_draft.editor_added": (self._materialize_notification,),
                "vote_session.closed": (self._apply_vote_outcome,),
            },
        )
        self._build_embeddings = DomainEventRunner(
            lambda context: open(context).events,
            "build_embeddings",
            {
                "build.submitted": (self._index_build_embedding,),
                "build.edited": (self._index_build_embedding,),
            },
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
        if self._event_wake_listener is not None:
            self._wake_on(self._event_wake_listener, ("core-domain-events",))
        if self._job_wake_listener is not None:
            self._wake_on(self._job_wake_listener, QUEUED_JOBS)

    def _wake_on(self, listener: PostgresWakeListener, names: tuple[str, ...]) -> None:
        """Wake the named jobs, those that are registered, whenever the listener is notified."""
        handles = tuple(self._jobs[name] for name in names if name in self._jobs)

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

    async def close(self) -> None:
        """Stop and await every worker job before application resources close."""
        await self._supervisor.close()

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
        def job(
            name: str,
            interval_seconds: float,
            run: Callable[[ActingContext], Awaitable[None]],
            *,
            critical: bool = True,
            run_immediately: bool = True,
        ) -> WorkerJobSpec:
            return WorkerJobSpec(
                name=name,
                interval_seconds=interval_seconds,
                critical=critical,
                operation=run,
                run_immediately=run_immediately,
            )

        event_interval = self._config.event_interval_seconds
        maintenance_interval = self._config.maintenance_interval_seconds
        # Process configuration decides which optional jobs exist, so any application can tell.
        probe = self._open(ActingContext.worker("job-registry"))
        jobs = [
            job("build-embeddings", event_interval, self._build_embeddings.process_batch, critical=False),
            job("core-domain-events", event_interval, self._process_events),
            job(
                "submission-schematics",
                5,
                self._process_submission_schematics,
                # Analysis waits on the independently supervised native job runner.
                critical=False,
            ),
            job("schematic-jobs", self._config.schematic_job_interval_seconds, self._process_schematic_jobs),
            job(
                "schematic-renders",
                self._config.schematic_job_interval_seconds,
                self._process_schematic_renders,
            ),
        ]
        if probe.mirror_build_image is not None:
            jobs.append(job("build-image-mirrors", 5, self._mirror_build_images, critical=False))
        if probe.preview_retained_image is not None:
            jobs.append(job("retained-image-previews", 60, self._preview_retained_images, critical=False))
        if probe.media_runner is not None:
            jobs.append(job("media-processing", self._config.media_job_interval_seconds, self._process_media_jobs))
        jobs.extend(
            (
                job(
                    "media-storage-cleanup",
                    self._config.media_cleanup_interval_seconds,
                    self._cleanup_media_storage,
                ),
                job(
                    "submission-finalization",
                    self._config.submission_finalization_interval_seconds,
                    self._process_submission_finalization,
                ),
                job("search-projections", event_interval, self._refresh_search),
                job("search-embeddings", event_interval, self._process_search_embeddings),
                job("record-maintenance", maintenance_interval, self._process_records),
                job(
                    "record-backstop",
                    max(maintenance_interval, 86400),
                    self._queue_record_backstop,
                    critical=False,
                    run_immediately=False,
                ),
                job("record-ranges", maintenance_interval, self._process_record_ranges),
                job("due-votes", maintenance_interval, self._close_due_votes),
                job("stale-build-locks", max(maintenance_interval, 300), self._clean_stale_build_locks),
                job(
                    "schematic-job-cleanup",
                    max(maintenance_interval, 300),
                    self._cleanup_schematic_jobs,
                ),
                job(
                    "schematic-preview-cleanup",
                    max(maintenance_interval, 300),
                    self._cleanup_schematic_previews,
                ),
                job("queue-health", maintenance_interval, lambda context: self._open(context).record_queue_health()),
            )
        )
        if (pool := self._schematic_pool) is not None:
            jobs.append(job("schematic-pool-health", maintenance_interval, lambda _context: pool.record_health()))
        jobs.extend(
            (
                job(
                    "notification-retention",
                    max(maintenance_interval, 3600),
                    self._cleanup_notifications,
                ),
                job(
                    "idempotency-retention",
                    max(maintenance_interval, 300),
                    self._cleanup_idempotency,
                ),
                job(
                    "submission-draft-expiry",
                    max(maintenance_interval, 300),
                    self._expire_submission_drafts,
                ),
                job(
                    "work-activity-retention",
                    max(maintenance_interval, 3600),
                    self._cleanup_work_activity,
                    critical=False,
                ),
                job(
                    "error-report-retention",
                    max(maintenance_interval, 300),
                    self._cleanup_error_reports,
                    critical=False,
                ),
                job(
                    "database-keepalive",
                    self._config.keepalive_interval_seconds,
                    lambda _context: self._keep_database_active(),
                    critical=False,
                    run_immediately=False,
                ),
            )
        )
        return tuple(jobs)

    async def _process_events(self, context: ActingContext) -> None:
        with trace_span("squid.worker.domain_events", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            await self._events.process_batch(context)

    # Queue polls have no span of their own: worker_execution traces each claimed job,
    # so a poll that finds nothing leaves no trace.
    async def _process_schematic_jobs(self, context: ActingContext) -> None:
        await self._schematic_jobs(context).process_batch()

    async def _process_schematic_renders(self, context: ActingContext) -> None:
        await self._schematic_renders(context).process_batch()

    async def _process_media_jobs(self, context: ActingContext) -> None:
        runner = self._open(context).media_runner
        assert runner is not None  # The job is only registered when media processing is configured.
        await runner.process_batch(limit=self._config.media_job_concurrency)

    async def _mirror_build_images(self, context: ActingContext) -> None:
        mirror = self._open(context).mirror_build_image
        assert mirror is not None  # The job is only registered when image mirroring is configured.
        await mirror()

    async def _preview_retained_images(self, context: ActingContext) -> None:
        preview = self._open(context).preview_retained_image
        assert preview is not None  # The job is only registered when image mirroring is configured.
        await preview()

    async def _process_submission_schematics(self, context: ActingContext) -> None:
        await self._open(context).submission_schematics.process_pending()

    async def _materialize_notification(self, event: DomainEvent, context: ActingContext) -> None:
        await MaterializeNotificationHandler(self._open(context).notifications).handle(event)

    async def _apply_vote_outcome(self, event: DomainEvent, context: ActingContext) -> None:
        application = self._open(context)
        await ApplyBuildVoteOutcomeHandler(application.votes, application.builds).handle(event)

    async def _index_build_embedding(self, event: DomainEvent, context: ActingContext) -> None:
        await self._open(context).embeddings.handle(event)

    async def _cleanup_media_storage(self, context: ActingContext) -> None:
        with trace_span("squid.worker.media_storage_cleanup", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            await self._open(context).media_cleanup.process_batch()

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

    async def _queue_record_backstop(self, context: ActingContext) -> None:
        await self._open(context).records.queue_backstop()

    async def _process_record_ranges(self, context: ActingContext) -> None:
        with trace_span("squid.worker.door_ranges", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            await self._open(context).range_publication.process_queue()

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
            await self._open(context).builds.clean_stale_locks(older_than=Instant.now().subtract(minutes=5))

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

    async with create_worker_runtime(config.runtime) as runtime, AsyncExitStack() as analyzers:
        schematic_config = config.runtime.schematics
        if schematic_config.enabled and engine_installed():
            # `running()` owns the workers' stderr pumps, and an anyio task group can only
            # be exited by the task that entered it -- this one.
            pool = SchematicWorkerPool(schematic_config)
            native_analyzer = await analyzers.enter_async_context(pool.running())
        else:
            native_analyzer = NullSchematicAnalyzer("The worker does not have the schematic engine installed.")
        # The worker subscribes to nothing, so its bus stays empty and the bridge is
        # purely an outbound path: a finished render tells the bot's panels to repaint.
        # Process-level wiring is the same in every application; open one to read it.
        startup = runtime.open(ActingContext.worker("worker-startup"))
        topic_bridge = (
            await startup.open_topic_bridge(LocalTopicBus()) if startup.open_topic_bridge is not None else None
        )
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
            runtime.open,
            runtime.keep_database_active,
            config.worker,
            schematic_jobs,
            schematic_renders,
            event_wake_listener=startup.event_wake_listener,
            job_wake_listener=startup.job_wake_listener,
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
            try:
                async with ProcessHealthServer(worker_ready, port=config.worker.health_port):
                    await stop.wait()
            finally:
                await worker.close()
                if topic_bridge is not None:
                    with anyio.move_on_after(3.0):
                        await topic_bridge.pool.close()
                    topic_bridge.pool.terminate()
                # The pool's own `running()` closes it; only the null analyzer, which owns
                # no task group and so is not on the stack, still needs closing here.
                if not isinstance(native_analyzer, SchematicWorkerPool):
                    await native_analyzer.aclose()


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
