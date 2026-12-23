"""Worker scheduling and readiness parity from one immutable registry."""

from dataclasses import FrozenInstanceError
from typing import override

import pytest

from squid.config import WorkerConfig
from squid.core.actors import ActingContext
from squid.core.media.application.jobs import MediaProcessingJobRunner
from squid.worker.app import WorkerJobSpec
from squid.worker.rendering import SchematicPreviewWorker
from tests.support.services import worker_application as checked_worker_application
from tests.unit.worker.fakes import DraftSchematicsRecorder, SupervisorRecorder, make_worker, worker_application


class MediaRunnerRecorder(MediaProcessingJobRunner):
    """Record normalization batches captured during registry construction."""

    def __init__(self) -> None:
        self.limits: list[int] = []

    @override
    async def process_batch(self, *, limit: int = 8) -> None:
        self.limits.append(limit)


class PreviewCleanupRecorder(SchematicPreviewWorker):
    def __init__(self) -> None:
        self.calls = 0

    @override
    async def cleanup(self, *, retention_hours: int = 24, limit: int = 50) -> int:
        self.calls += 1
        return 1


@pytest.mark.parametrize("media_enabled", [False, True])
async def test_worker_scheduling_and_readiness_derive_from_the_same_registry(media_enabled: bool) -> None:
    def media_runner(context: ActingContext) -> MediaProcessingJobRunner:
        raise AssertionError(f"Unexpected media runner for {context}")

    supervisor = SupervisorRecorder()
    worker = make_worker(
        media_runner=media_runner if media_enabled else None,
        config=WorkerConfig(media_job_interval_seconds=5, maintenance_interval_seconds=11),
        supervisor=supervisor,
    )

    assert not worker.is_ready()
    worker.start()
    assert worker.is_ready()

    registered_names = tuple(spec.name for spec in worker.job_specs)
    assert tuple(job.name for job in supervisor.jobs) == registered_names
    assert ("media-processing" in registered_names) is media_enabled
    queued = {"schematic-jobs", "schematic-gpu-jobs", "schematic-renders", "submission-finalization"}
    if media_enabled:
        queued.add("media-processing")
    assert {spec.name for spec in worker.job_specs if spec.wake_on == "jobs"} == queued
    assert {spec.name for spec in worker.job_specs if spec.wake_on == "events"} == {"core-domain-events"}
    supervisor.handles["record-backstop"].finished.set()
    assert worker.is_ready()
    supervisor.handles["record-maintenance"].finished.set()
    assert not worker.is_ready()


def test_worker_job_specs_are_frozen_values() -> None:
    async def run(_context: ActingContext) -> None:
        pass

    spec = WorkerJobSpec("example", 1, critical=True, operation=run)

    with pytest.raises(FrozenInstanceError):
        spec.name = "changed"  # type: ignore[misc]


async def test_media_job_opens_its_runner_for_the_current_execution() -> None:
    runner = MediaRunnerRecorder()
    contexts: list[ActingContext] = []

    def media_runner(context: ActingContext) -> MediaProcessingJobRunner:
        contexts.append(context)
        return runner

    worker = make_worker(media_runner=media_runner, config=WorkerConfig(media_job_concurrency=3))
    media_job = next(spec for spec in worker.job_specs if spec.name == "media-processing")

    context = ActingContext.worker(media_job.name)
    await media_job.operation(context)

    assert contexts == [context]
    assert runner.limits == [3]


async def test_preview_cleanup_is_registered_with_worker_maintenance() -> None:
    previews = PreviewCleanupRecorder()
    worker = make_worker(
        worker_application(),
        config=WorkerConfig(maintenance_interval_seconds=11),
        schematic_renders=previews,
    )
    cleanup = next(spec for spec in worker.job_specs if spec.name == "schematic-preview-cleanup")

    await cleanup.operation(ActingContext.worker(cleanup.name))

    assert cleanup.interval_seconds == 300
    assert previews.calls == 1


async def test_draft_schematic_processing_runs_independently_of_native_jobs() -> None:
    calls: list[str] = []

    class Schematics(DraftSchematicsRecorder):
        @override
        async def process_pending(self, *, limit: int = 4) -> None:
            calls.append("processed")

    worker = make_worker(checked_worker_application(submission_schematics=Schematics()))
    processing = next(spec for spec in worker.job_specs if spec.name == "submission-schematics")
    assert not processing.critical
    assert "schematic-jobs" in {spec.name for spec in worker.job_specs}
    await processing.operation(ActingContext.worker(processing.name))
    assert calls == ["processed"]
