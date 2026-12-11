"""Retention for the work activity log that traces queue and event work to its invocation."""

from typing import Protocol

from whenever import Instant, TimeDelta

from squid.core.actors import Actor
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory

WORK_ACTIVITY_RETENTION = TimeDelta(hours=30 * 24)


class WorkActivityRepository(Protocol):
    async def delete_before(self, cutoff: Instant, *, limit: int) -> int: ...


class WorkActivityUnitOfWork(UnitOfWork, Protocol):
    @property
    def work_activity(self) -> WorkActivityRepository: ...


async def purge_work_activity(
    uow_factory: UnitOfWorkFactory[WorkActivityUnitOfWork], *, actor: Actor, batch_size: int = 10_000
) -> int:
    """Delete activity older than `WORK_ACTIVITY_RETENTION` and return how many rows went.

    Each batch commits on its own so no delete holds locks for long. Traces that reach past the
    window stop at the oldest surviving transition.
    """
    actor.require_worker()
    if batch_size < 1:
        msg = "Work activity purge batch size must be positive."
        raise ValueError(msg)
    cutoff = Instant.now() - WORK_ACTIVITY_RETENTION
    deleted = 0
    while True:
        async with uow_factory() as uow:
            batch = await uow.work_activity.delete_before(cutoff, limit=batch_size)
            await uow.commit()
        deleted += batch
        if batch < batch_size:
            return deleted
