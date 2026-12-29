"""Provide application services and manage work that lasts for a process's lifetime.

Each process opens an application for its role, HTTP API, Discord bot or background
worker, once per invocation. ApplicationRuntime pairs that opener with dependency
checks and resource cleanup. BackgroundTaskSupervisor owns ongoing jobs so shutdown
can cancel them and wait for their cleanup before the process exits.
"""

import asyncio
import logging
import math
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Collection, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from types import TracebackType
from typing import Any, Self

import anyio
import discord
from anyio.abc import TaskGroup
from whenever import Instant

from squid.core.accounts.application import AccountService
from squid.core.accounts.infrastructure.export import AccountExports
from squid.core.actors import ActingContext
from squid.core.answer_cache import AnswerSharing
from squid.core.artifacts import ArtifactStore
from squid.core.auth.application import ApiKeyService
from squid.core.auth.application.viewer import ViewerQueries
from squid.core.auth.application.web import WebSessionService
from squid.core.auth.impersonation import ImpersonationService
from squid.core.builds.application import (
    BuildCompatibilityService,
    BuildEmbeddingService,
    BuildInferenceService,
    BuildQueryService,
    BuildService,
    RestrictionService,
)
from squid.core.builds.application.moderation import BuildModeration
from squid.core.builds.application.ports import BuildSchematicSummaryProvider
from squid.core.builds.application.staged_edits import StagedBuildEdits
from squid.core.builds.application.tag_review import TagReview
from squid.core.catalogue.application import CatalogueStatsService
from squid.core.catalogue_exports import CatalogueExports
from squid.core.cli_auth import CliAuthorizationService
from squid.core.collections.favourites import FavouriteService
from squid.core.collections.saved_filters import SavedFilterService
from squid.core.collections.service import CollectionService
from squid.core.conversations.application import CaseForum, Conversations
from squid.core.diagnostics.application import ErrorReportService
from squid.core.diagnostics.log_capture import captured, install_log_capture
from squid.core.door_ranges.application.publication import RangePublicationService
from squid.core.edits.application import EditRunner
from squid.core.events.application import DomainEventService
from squid.core.events.infrastructure.listener import DomainEventWakeListener
from squid.core.idempotency import IdempotencyService
from squid.core.media.application.build_media import PublishedBuildMedia
from squid.core.media.application.image_mirrors import BuildMediaWorker
from squid.core.media.application.jobs import MediaProcessingJobRunner, MediaProcessingJobService, MediaStorageCleanup
from squid.core.messages.application import MessageService
from squid.core.minecraft_auth.application import InstallationCredentialService, PlayerAuthorizationService
from squid.core.notifications import NotificationService
from squid.core.observability import (
    add_counter,
    correlated_log_buffer,
    correlation_reference,
    correlation_scope,
    record_gauge,
    record_histogram,
)
from squid.core.permissions.application import (
    PermissionAdministrationService,
    PermissionEpochWatcher,
    PermissionService,
)
from squid.core.permissions.application.epoch import POLL_INTERVAL_SECONDS as PERMISSION_POLL_INTERVAL_SECONDS
from squid.core.persistence.wake_listener import PostgresWakeListener
from squid.core.posts.application import PostService
from squid.core.records.application import (
    PublicRecordQueryService,
    RecordAdministrationService,
    RecordComputationService,
    RecordService,
)
from squid.core.records.application.doors.any_opening import OpeningRecordService
from squid.core.records.application.doors.queries import DoorRecordQueryService
from squid.core.records.application.preview import RecordPreviews
from squid.core.reports.application import CatalogueReports
from squid.core.review_queues import ReviewHistory
from squid.core.schematics.application import SchematicJobService, SchematicRenderJobService, SchematicService
from squid.core.search.application import SearchEmbeddingService, SearchService
from squid.core.search.application.positions import CataloguePositions
from squid.core.settings.application import SettingsService
from squid.core.starboard.application import StarboardService
from squid.core.submissions.application import (
    SubmissionDraftService,
    SubmissionFinalizationService,
    SubmissionFinalizationWorker,
    SubmissionFormService,
)
from squid.core.submissions.application.attachment_uploads import DraftAttachmentUploads
from squid.core.submissions.application.decisions import SubmissionReviews
from squid.core.submissions.application.inference_runs import SubmissionInferenceRuns
from squid.core.submissions.application.intake import SubmissionAttachmentIntake
from squid.core.submissions.application.recalculation import RecalculationProposalService
from squid.core.submissions.application.schematics import DraftSchematicService
from squid.core.suggestions.application import SuggestionService
from squid.core.sync import DiscordReconciliationService
from squid.core.tags.application import TagService
from squid.core.versions.application.services import VersionService
from squid.core.voting.application import VoteService
from squid.core.voting.application.recount import BallotRecounter, VoteCardReactions
from squid.core.worker_context import worker_execution
from squid_reactivity.topics import TopicBus
from squid_storage import PostgresTopicBridge

logger = logging.getLogger(__name__)

type TopicBridgeFactory = Callable[[TopicBus], Awaitable[PostgresTopicBridge | None]]


class RuntimeJob(StrEnum):
    """Stable process job names; resource-specific jobs may use dynamic names."""

    PERMISSION_EPOCH = "permission-epoch"
    PERMISSION_LISTENER = "permission-epoch-listener"
    LOG_CAPTURE = "error-log-capture"
    LAYOUT = "layout-runtime"
    INTERACTION_METRICS = "interaction-metrics"
    TOPIC_BRIDGE = "layout-topic-bridge"


PERMISSION_EPOCH_JOB = RuntimeJob.PERMISSION_EPOCH
"""Name of the job every process runs to keep its permission cache current."""


@dataclass(frozen=True, slots=True)
class ApiApplication:
    """Capabilities of the HTTP API process, acting for one invocation."""

    favourites: FavouriteService
    saved_filters: SavedFilterService
    collections: CollectionService
    catalogue_reports: CatalogueReports
    catalogue_exports: CatalogueExports
    account_exports: AccountExports

    settings: SettingsService
    edits: EditRunner

    build_compatibility: BuildCompatibilityService
    builds: BuildService
    build_moderation: BuildModeration
    messages: MessageService
    error_reports: ErrorReportService
    api_keys: ApiKeyService | None
    web_auth: WebSessionService | None
    cli_authorization: CliAuthorizationService | None
    idempotency: IdempotencyService
    notifications: NotificationService
    build_queries: BuildQueryService
    permissions: PermissionService
    permission_admin: PermissionAdministrationService
    permission_epoch: PermissionEpochWatcher
    answer_sharing: AnswerSharing
    records: RecordService
    record_administration: RecordAdministrationService
    public_records: PublicRecordQueryService
    door_record_queries: DoorRecordQueryService
    opening_records: OpeningRecordService
    catalogue_stats: CatalogueStatsService
    range_publication: RangePublicationService
    schematics: SchematicService
    search: SearchService
    tags: TagService
    tag_review: TagReview
    submission_forms: SubmissionFormService
    submission_drafts: SubmissionDraftService
    submission_finalization: SubmissionFinalizationService
    submission_schematics: DraftSchematicService
    submission_recalculations: RecalculationProposalService
    submission_uploads: DraftAttachmentUploads
    submission_intake: SubmissionAttachmentIntake
    submission_inference: SubmissionInferenceRuns
    suggestions: SuggestionService
    media_jobs: MediaProcessingJobService | None
    minecraft_installations: InstallationCredentialService | None
    minecraft_player_authorization: PlayerAuthorizationService | None
    accounts: AccountService
    versions: VersionService
    votes: VoteService
    impersonation: ImpersonationService
    record_previews: RecordPreviews
    submission_reviews: SubmissionReviews
    conversations: Conversations
    review_history: ReviewHistory
    viewer_queries: ViewerQueries
    published_build_media: PublishedBuildMedia | None = None


@dataclass(frozen=True, slots=True)
class BotApplication:
    """Capabilities of Discord gateway features, acting for one invocation."""

    build_compatibility: BuildCompatibilityService
    favourites: FavouriteService
    saved_filters: SavedFilterService
    catalogue_positions: CataloguePositions
    staged_build_edits: StagedBuildEdits
    collections: CollectionService
    record_previews: RecordPreviews
    builds: BuildService
    catalogue_stats: CatalogueStatsService
    build_moderation: BuildModeration
    catalogue_reports: CatalogueReports
    error_reports: ErrorReportService
    build_inference: BuildInferenceService
    submission_forms: SubmissionFormService
    submission_drafts: SubmissionDraftService
    submission_finalization: SubmissionFinalizationService
    submission_schematics: DraftSchematicService
    submission_recalculations: RecalculationProposalService
    submission_uploads: DraftAttachmentUploads
    submission_intake: SubmissionAttachmentIntake
    submission_inference: SubmissionInferenceRuns
    restrictions: RestrictionService
    build_queries: BuildQueryService
    messages: MessageService
    posts: PostService
    permissions: PermissionService
    permission_admin: PermissionAdministrationService
    permission_epoch: PermissionEpochWatcher
    records: RecordService
    public_records: PublicRecordQueryService
    record_administration: RecordAdministrationService
    schematics: SchematicService
    search: SearchService
    tags: TagService
    tag_review: TagReview
    settings: SettingsService
    edits: EditRunner
    starboards: StarboardService
    suggestions: SuggestionService
    accounts: AccountService
    versions: VersionService
    votes: VoteService
    impersonation: ImpersonationService
    vote_cards: Callable[[discord.Client], VoteCardReactions]
    """Build the vote card adapter for the bot's own client, which bootstrap cannot see."""
    discord_reconciliation: DiscordReconciliationService
    domain_events: DomainEventService
    notifications: NotificationService
    conversations: Conversations
    case_forum: CaseForum
    submission_reviews: SubmissionReviews
    viewer_queries: ViewerQueries
    schematic_summaries: BuildSchematicSummaryProvider | None = None
    published_build_media: PublishedBuildMedia | None = None
    open_topic_bridge: TopicBridgeFactory | None = None


@dataclass(frozen=True, slots=True)
class WorkerApplication:
    """Capabilities of background jobs, acting for one worker execution."""

    builds: BuildService
    error_reports: ErrorReportService
    artifacts: ArtifactStore
    votes: VoteService
    ballot_recounter: BallotRecounter | None
    """Recounts a poll from its cards before the deadline closes it; None without a Discord token."""
    range_publication: RangePublicationService
    records: RecordComputationService
    events: DomainEventService
    notifications: NotificationService
    conversations: Conversations
    submission_reviews: SubmissionReviews
    settings: SettingsService
    schematics: SchematicService
    schematic_jobs: SchematicJobService
    schematic_renders: SchematicRenderJobService
    media_cleanup: MediaStorageCleanup
    submission_finalization: SubmissionFinalizationWorker
    submission_drafts: SubmissionDraftService
    submission_schematics: DraftSchematicService
    submission_inference: SubmissionInferenceRuns
    embeddings: BuildEmbeddingService
    search_embeddings: SearchEmbeddingService
    refresh_search_index: Callable[[], Awaitable[tuple[int, int]]]
    purge_idempotency: Callable[[], Awaitable[int]]
    purge_edit_outcomes: Callable[[], Awaitable[int]]
    purge_work_activity: Callable[[], Awaitable[int]]
    purge_web_sessions: Callable[[], Awaitable[int]]
    fill_discord_usernames: Callable[[], Awaitable[int]]


@dataclass(frozen=True, slots=True)
class ApplicationRuntime[AppT]:
    """Open a process's application per invocation and own its readiness and cleanup callbacks.

    Composition code supplies `open`, which builds the application acting for one context.
    Use this runtime as an async context manager to close process resources on exit; call
    ready separately when checking whether the process can serve work.
    """

    open: Callable[[ActingContext], AppT]
    close_resources: Callable[[], Awaitable[None]]
    keep_database_active: Callable[[], Awaitable[None]]
    check_readiness: Callable[[], Awaitable[None]] | None = None

    async def close(self) -> None:
        await self.close_resources()

    async def ready(self) -> None:
        """Raise when a required process dependency is unavailable."""
        check = self.check_readiness or self.keep_database_active
        await check()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkerRuntime(ApplicationRuntime[WorkerApplication]):
    """Process resources and job factories available before any worker invocation."""

    record_queue_health: Callable[[], Awaitable[None]]
    event_wake_listener: DomainEventWakeListener | None = None
    job_wake_listener: PostgresWakeListener | None = None
    open_topic_bridge: TopicBridgeFactory | None = None
    media_runner: Callable[[ActingContext], MediaProcessingJobRunner] | None = None
    build_media: Callable[[ActingContext], BuildMediaWorker] | None = None


LOG_CAPTURE_JOB = RuntimeJob.LOG_CAPTURE
"""Name of the job that stores logged exceptions as error reports."""


def start_log_capture(
    supervisor: BackgroundTaskSupervisor,
    reports: Callable[[ActingContext], ErrorReportService],
    *,
    enabled: bool = True,
    capacity: int = 256,
) -> None:
    """Start collecting logged exceptions as error reports when enabled.

    Queue workers often catch failures and log them before retrying or stopping
    a job. Log capture makes those failures available even though they never
    reach the supervisor as exceptions.
    """
    if not enabled:
        return
    handler = install_log_capture(capacity=capacity)
    supervisor.start(handler.run(reports), name=LOG_CAPTURE_JOB)


def start_permission_epoch_watch(
    supervisor: BackgroundTaskSupervisor,
    watcher: PermissionEpochWatcher,
) -> None:
    """Start polling for permission changes and listen for wake hints when configured.

    Polling keeps the cache current even if PostgreSQL notifications are missed.
    The optional listener lets the process notice changes sooner.
    """
    supervisor.start_periodic(
        lambda _context: watcher.refresh(),
        name=PERMISSION_EPOCH_JOB,
        interval=PERMISSION_POLL_INTERVAL_SECONDS,
    )
    if watcher.listener is not None:
        supervisor.start(watcher.listen(), name=RuntimeJob.PERMISSION_LISTENER)


@dataclass(eq=False, slots=True)
class JobHandle:
    """A supervised task, cancellable independently of its siblings.

    Task groups cancel as a unit, so per-job cancellation needs a scope of its
    own. The handle carries that scope plus a completion event, because
    ``start_soon`` returns nothing to await.
    """

    name: str
    scope: anyio.CancelScope
    finished: anyio.Event
    _wake: asyncio.Event = field(default_factory=asyncio.Event)

    def cancel(self) -> None:
        """Ask this job to stop without waiting for it."""
        self.scope.cancel()

    def wake(self) -> None:
        """Start a periodic job's next run now instead of after its interval.

        A wake during a run starts another as soon as it finishes. Other jobs ignore it.
        """
        self._wake.set()


class BackgroundTaskSupervisor:
    """Own process background tasks and await every task during shutdown.

    The supervisor must be entered with ``async with supervisor.running()``
    before any work is started, and that ``async with`` has to live in the task
    that owns the process, since a task group can only be exited by the task
    that entered it.
    """

    def __init__(self, *, shutdown_timeout: float = 10.0) -> None:
        self._shutdown_timeout = shutdown_timeout
        self._task_group: TaskGroup | None = None
        self._handles: set[JobHandle] = set()
        self._closing = False
        self._last_success: dict[str, Instant] = {}
        self._error_reports: Callable[[ActingContext], ErrorReportService] | None = None

    def capture_failures_into(self, reports: Callable[[ActingContext], ErrorReportService] | None) -> None:
        """Choose how periodic jobs open their error reports, or disable capture with `None`.

        A failed run's report is stored as that run. Failures are still logged when
        capture is disabled.
        """
        self._error_reports = reports

    @asynccontextmanager
    async def running(self) -> AsyncGenerator[Self]:
        """Hold the task group that owns every supervised job."""
        if self._task_group is not None:
            msg = "The background task supervisor is already running."
            raise RuntimeError(msg)
        async with anyio.create_task_group() as task_group:
            self._task_group = task_group
            try:
                yield self
            finally:
                await self.close()
                # Cancel the group too if individual jobs missed the deadline.
                # Exiting still waits for every child, including shielded work.
                task_group.cancel_scope.cancel()

    @property
    def last_success(self) -> dict[str, Instant]:
        """Return a snapshot of successful periodic-job heartbeats."""
        return dict(self._last_success)

    def is_healthy(self, required: Collection[str], *, max_age_seconds: float) -> bool:
        """Return whether every required job completed successfully within the allowed age."""
        if not math.isfinite(max_age_seconds) or max_age_seconds <= 0:
            msg = "Background heartbeat age must be positive."
            raise ValueError(msg)
        now = Instant.now()
        return all(
            (last_success := self._last_success.get(name)) is not None
            and (now - last_success).total("seconds") <= max_age_seconds
            for name in required
        )

    def start(self, coroutine: Coroutine[Any, Any, None], *, name: str) -> JobHandle:
        """Start a job and return a handle for cancellation and completion.

        Raise `RuntimeError` and close the supplied coroutine if the supervisor has
        not started or is closing. A job failure is logged without cancelling siblings.
        """
        return self._launch(coroutine, JobHandle(name=name, scope=anyio.CancelScope(), finished=anyio.Event()))

    def start_periodic(
        self,
        operation: Callable[[ActingContext], Awaitable[None]],
        *,
        name: str,
        interval: float,
        run_immediately: bool = True,
    ) -> JobHandle:
        """Run an operation repeatedly, waiting `interval` seconds after each run.

        Each run is a worker invocation named `name`, passed to `operation`.
        Failures are logged and the next run is still scheduled. Successful runs
        update the heartbeat under `name`. By default the first run starts at once;
        set `run_immediately=False` to wait one interval first.
        """
        if not math.isfinite(interval) or interval <= 0:
            msg = "Periodic job interval must be positive."
            raise ValueError(msg)
        handle = JobHandle(name=name, scope=anyio.CancelScope(), finished=anyio.Event())
        return self._launch(
            self._run_periodic(
                operation, name=name, interval=interval, run_immediately=run_immediately, wake=handle._wake
            ),
            handle,
        )

    async def close(self) -> None:
        """Stop accepting work, cancel jobs, and wait up to the shutdown timeout.

        Log jobs that miss the deadline. Leaving `running()` still waits for the task
        group, so a job that shields cancellation can delay process exit.
        """
        if self._closing:
            return
        self._closing = True
        await self._stop(tuple(self._handles), description="Background tasks")

    async def cancel(self, *handles: JobHandle) -> None:
        """Cancel and await a feature's owned tasks without closing the process supervisor."""
        await self._stop(handles, description="Feature background tasks")

    async def _stop(self, handles: tuple[JobHandle, ...], *, description: str) -> None:
        if not handles:
            return
        for handle in handles:
            handle.cancel()
        with anyio.move_on_after(self._shutdown_timeout):
            for handle in handles:
                await handle.finished.wait()
        pending = [handle.name for handle in handles if not handle.finished.is_set()]
        if pending:
            logger.error(
                "%s did not stop before the shutdown deadline",
                description,
                extra={"squid.tasks": len(pending), "squid.task.names": pending},
            )

    def _launch(self, coroutine: Coroutine[Any, Any, None], handle: JobHandle) -> JobHandle:
        if self._task_group is None:
            coroutine.close()
            msg = "Cannot start background work before the supervisor is running."
            raise RuntimeError(msg)
        if self._closing:
            coroutine.close()
            msg = "Cannot start background work while the supervisor is closing."
            raise RuntimeError(msg)
        self._handles.add(handle)
        self._task_group.start_soon(self._run_owned, coroutine, handle, name=handle.name)
        return handle

    async def _run_periodic(
        self,
        operation: Callable[[ActingContext], Awaitable[None]],
        *,
        name: str,
        interval: float,
        run_immediately: bool,
        wake: asyncio.Event,
    ) -> None:
        if not run_immediately:
            await _wait_for_wake(wake, interval)
        while True:
            started = time.perf_counter()
            attributes = {"squid.job.name": name}
            # One correlation per run, so a failure's stored report carries the lines this run
            # logged rather than a slice of whatever else the process was doing. The logging call
            # stays inside the scope; only then does it carry the id the report is filed under.
            with worker_execution(name) as context, correlation_scope() as correlation:
                try:
                    await operation(context)
                except anyio.get_cancelled_exc_class():
                    raise
                except Exception as error:
                    # Captured before logging, so the tail is the run rather than an echo of the
                    # traceback the report already holds.
                    await self._capture(error, name=name, correlation=correlation, context=context)
                    logger.exception(
                        "Background job %s failed",
                        name,
                        extra={"squid.job.error_id": correlation, **captured()},
                    )
                    outcome = "error"
                else:
                    outcome = "ok"
                    self._last_success[name] = Instant.now()
                    record_gauge("squid.background.job.last_success", time.time(), attributes=attributes)
                run_attributes = {**attributes, "squid.outcome": outcome}
                add_counter("squid.background.job.runs", attributes=run_attributes)
                record_histogram(
                    "squid.background.job.duration", time.perf_counter() - started, attributes=run_attributes
                )
            await _wait_for_wake(wake, interval)

    async def _capture(self, error: BaseException, *, name: str, correlation: str, context: ActingContext) -> None:
        """Store a periodic job failure and log any error from the reporting service."""
        if self._error_reports is None:
            return
        try:
            buffer = correlated_log_buffer()
            await self._error_reports(context).record(
                error,
                correlation_id=correlation,
                reference=correlation_reference(correlation),
                surface="background_job",
                origin=name,
                details={"job": name},
                log_tail=buffer.drain(correlation) if buffer is not None else (),
            )
        except Exception:
            logger.exception("Could not capture a background job failure [job=%s]", name)

    async def _run_owned(self, coroutine: Coroutine[Any, Any, None], handle: JobHandle) -> None:
        try:
            with handle.scope, worker_execution(handle.name):
                await coroutine
        except Exception:
            # Letting a failure escape would cancel every sibling in the task group.
            if not self._closing:
                logger.exception("Background task %s stopped unexpectedly", handle.name)
        finally:
            self._handles.discard(handle)
            handle.finished.set()


async def _wait_for_wake(wake: asyncio.Event, interval: float) -> None:
    """Wait out a periodic job's interval, returning early if its handle was woken."""
    with anyio.move_on_after(interval):
        await wake.wait()
    wake.clear()
