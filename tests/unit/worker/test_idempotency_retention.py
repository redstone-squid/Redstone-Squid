"""Worker scheduling tests for bounded idempotency replay retention."""

from squid.config import WorkerConfig
from tests.support.database import TEST_WORKER
from tests.unit.worker.fakes import MaintenanceRecorder, SupervisorRecorder, make_worker, worker_application


async def test_worker_schedules_and_invokes_explicit_idempotency_purge() -> None:
    maintenance = MaintenanceRecorder(purge_result=3)
    supervisor = SupervisorRecorder()
    worker = make_worker(
        worker_application(maintenance=maintenance),
        config=WorkerConfig(maintenance_interval_seconds=30),
        supervisor=supervisor,
    )

    worker.start()

    retention_job = supervisor.job("idempotency-retention")
    assert retention_job.interval == 300
    await retention_job.operation(TEST_WORKER)
    assert maintenance.purge_calls == 1
