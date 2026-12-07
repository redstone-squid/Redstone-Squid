"""Job queue inserts wake the worker; its claims do not."""

import asyncio
from functools import partial

import anyio
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.persistence.wake_listener import WORKER_JOBS_CHANNEL, PostgresWakeListener
from squid.core.schematics.application.jobs import SchematicJobService
from tests.support.database import TEST_WORKER


async def test_queued_job_notifies_and_claiming_it_does_not(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    engine = migrated_session_factory.kw["bind"]
    listener = PostgresWakeListener(
        SecretStr(engine.url.render_as_string(hide_password=False)), channel=WORKER_JOBS_CHANNEL
    )
    jobs = SchematicJobService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        actor=TEST_WORKER.effective,
    )
    wakes: asyncio.Queue[None] = asyncio.Queue()

    async def woken() -> None:
        wakes.put_nowait(None)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(listener.run, woken)
        with anyio.fail_after(5):
            await wakes.get()  # The listener wakes once on connecting.

        await jobs.submit("analyze", {}, ())
        with anyio.fail_after(5):
            await wakes.get()

        (claimed,) = await jobs.claim(limit=1)
        assert claimed.operation == "analyze"
        # A claim that notified would wake the worker into another claim; give a stray notification time to land.
        await anyio.sleep(0.5)
        assert wakes.empty()
        tasks.cancel_scope.cancel()
