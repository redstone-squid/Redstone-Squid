"""Retention for the work activity log that traces queue and event work to its invocation."""

from typing import Protocol

from whenever import Instant, TimeDelta

from squid.core.actors import ActingContext
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory
from squid.core.worker_context import worker_scope

WORK_ACTIVITY_RETENTION = TimeDelta(hours=30 * 24)


class WorkActivityRepository(Protocol):
    async def delete_before(self, cutoff: Instant, *, limit: int) -> int: ...


class WorkActivityUnitOfWork(UnitOfWork, Protocol):
    @property
    def work_activity(self) -> WorkActivityRepository: ...


async def purge_work_activity(
    uow_factory: UnitOfWorkFactory[WorkActivityUnitOfWork], *, context: ActingContext, batch_size: int = 10_000
) -> int:
    """Delete activity older than `WORK_ACTIVITY_RETENTION` and return how many rows went.

    Each batch commits on its own so no delete holds locks for long. Traces that reach past the
    window stop at the oldest surviving transition.
    """
    cutoff = Instant.now() - WORK_ACTIVITY_RETENTION
    deleted = 0
    with worker_scope(context):
        while True:
            async with uow_factory() as uow:
                batch = await uow.work_activity.delete_before(cutoff, limit=batch_size)
                await uow.commit()
            deleted += batch
            if batch < batch_size:
                return deleted
