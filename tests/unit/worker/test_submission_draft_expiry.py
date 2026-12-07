"""Worker scheduling coverage for synchronized-draft retention."""

from squid.config import WorkerConfig
from tests.support.database import TEST_WORKER
from tests.unit.worker.fakes import MaintenanceRecorder, SupervisorRecorder, make_worker, worker_application


async def test_worker_schedules_and_invokes_bounded_draft_expiry() -> None:
    maintenance = MaintenanceRecorder(expiry_result=2)
    supervisor = SupervisorRecorder()
    worker = make_worker(
        worker_application(maintenance=maintenance),
        config=WorkerConfig(maintenance_interval_seconds=30),
        supervisor=supervisor,
    )

    worker.start()

    expiry_job = supervisor.job("submission-draft-expiry")
    assert expiry_job.interval == 300
    await expiry_job.operation(TEST_WORKER)
    assert maintenance.expiry_calls == 1
