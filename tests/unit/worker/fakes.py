"""Stateful worker fakes shared by scheduling tests."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import override

import anyio
from whenever import Instant

from squid.config import WorkerConfig
from squid.core.actors import ActingContext
from squid.core.diagnostics.application import ErrorReportService
from squid.core.events import DomainEventService
from squid.core.media.application.jobs import MediaProcessingJobRunner, MediaStorageCleanup
from squid.core.notifications import NotificationService
from squid.core.schematics.infrastructure.durable import SchematicJobRunner
from squid.core.schematics.infrastructure.worker import SchematicWorkerPool
from squid.core.submissions.application.drafts import SubmissionDraftService
from squid.core.submissions.application.inference_runs import SubmissionInferenceRuns
from squid.core.submissions.application.schematics import DraftSchematicService
from squid.runtime import BackgroundTaskSupervisor, JobHandle, WorkerApplication, WorkerRuntime
from squid.worker.app import DatabaseWorker
from squid.worker.rendering import SchematicPreviewWorker
from tests.support.services import unconfigured
from tests.support.services import worker_application as checked_worker_services


def make_worker(
    application: WorkerApplication | None = None,
    *,
    config: WorkerConfig | None = None,
    media_runner: Callable[[ActingContext], MediaProcessingJobRunner] | None = None,
    supervisor: BackgroundTaskSupervisor | None = None,
    schematic_renders: SchematicPreviewWorker | None = None,
    schematic_pool: SchematicWorkerPool | None = None,
) -> DatabaseWorker:
    """Construct a worker with signature-checked defaults for unrelated infrastructure."""

    async def noop() -> None:
        pass

    def open_application(context: ActingContext) -> WorkerApplication:
        if application is None:
            raise AssertionError(f"Unexpected worker application for {context}")
        return application

    return DatabaseWorker(
        WorkerRuntime(open_application, noop, noop, record_queue_health=noop, media_runner=media_runner),
        config or WorkerConfig(),
        lambda _context: unconfigured(SchematicJobRunner),
        lambda _context: schematic_renders if schematic_renders is not None else unconfigured(SchematicPreviewWorker),
        supervisor=supervisor,
        schematic_pool=schematic_pool,
    )


class MediaCleanupRecorder(MediaStorageCleanup):
    """Record storage cleanup batches without constructing persistence."""

    def __init__(self) -> None:
        self.processed = 0

    @override
    async def process_batch(self, *, limit: int = 100) -> None:
        self.processed += 1


@dataclass(slots=True)
class MaintenanceRecorder:
    """Record calls to callable maintenance capabilities."""

    purge_result: int = 0
    expiry_result: int = 0
    purge_calls: int = 0
    expiry_calls: int = 0

    async def purge_idempotency(self) -> int:
        self.purge_calls += 1
        return self.purge_result

    async def purge_work_activity(self) -> int:
        return 0


class DraftExpiryRecorder(SubmissionDraftService):
    """Count expiry batches for a `MaintenanceRecorder`."""

    def __init__(self, maintenance: MaintenanceRecorder) -> None:
        self._maintenance = maintenance

    @override
    async def expire_due(self, *, limit: int = 100, now: Instant | None = None) -> int:
        self._maintenance.expiry_calls += 1
        return self._maintenance.expiry_result


class DraftSchematicsRecorder(DraftSchematicService):
    """Accept the schematic work that follows draft expiry."""

    def __init__(self) -> None:
        pass

    @override
    async def process_pending(self, *, limit: int = 4) -> None:
        pass

    @override
    async def cleanup(self, *, limit: int = 20) -> None:
        pass


class InferenceRunsRecorder(SubmissionInferenceRuns):
    """Accept the inference cleanup that follows draft expiry."""

    def __init__(self) -> None:
        pass

    @override
    async def cleanup(self) -> None:
        pass


@dataclass(frozen=True, slots=True)
class ScheduledJob:
    """One periodic operation registered with the worker supervisor."""

    operation: Callable[[ActingContext], Awaitable[None]]
    name: str
    interval: float
    run_immediately: bool


@dataclass(slots=True)
class SupervisorRecorder(BackgroundTaskSupervisor):
    """Record worker ownership and readiness requests without starting tasks."""

    jobs: list[ScheduledJob] = field(default_factory=list)
    handles: dict[str, JobHandle] = field(default_factory=dict)
    captured_errors: Callable[[ActingContext], ErrorReportService] | None = None

    @override
    def capture_failures_into(self, reports: Callable[[ActingContext], ErrorReportService] | None) -> None:
        self.captured_errors = reports

    @override
    def start_periodic(
        self,
        operation: Callable[[ActingContext], Awaitable[None]],
        *,
        name: str,
        interval: float,
        run_immediately: bool = True,
    ) -> JobHandle:
        self.jobs.append(ScheduledJob(operation, name, interval, run_immediately))
        handle = JobHandle(name, anyio.CancelScope(), anyio.Event())
        self.handles[name] = handle
        return handle

    def job(self, name: str) -> ScheduledJob:
        return next(job for job in self.jobs if job.name == name)


def worker_application(
    *,
    cleanup: MediaCleanupRecorder | None = None,
    maintenance: MaintenanceRecorder | None = None,
    events: DomainEventService | None = None,
    notifications: NotificationService | None = None,
) -> WorkerApplication:
    """Build the worker service graph around the stateful services these scheduling tests observe."""
    maintenance = maintenance or MaintenanceRecorder()
    observed: dict[str, object] = {
        "media_cleanup": cleanup or MediaCleanupRecorder(),
        "purge_idempotency": maintenance.purge_idempotency,
        "purge_work_activity": maintenance.purge_work_activity,
        "submission_drafts": DraftExpiryRecorder(maintenance),
        "submission_schematics": DraftSchematicsRecorder(),
        "submission_inference": InferenceRunsRecorder(),
    }
    if events is not None:
        observed["events"] = events
    if notifications is not None:
        observed["notifications"] = notifications
    return checked_worker_services(**observed)
