"""Drain durable Discord reconciliation work."""

import logging
from typing import TYPE_CHECKING, override

import anyio
from discord.ext.commands import Cog

from squid.core.actors import ActingContext
from squid.core.diagnostics.log_capture import work_lost
from squid.core.observability import TraceSurface, trace_span
from squid.core.posts.topics import resource_topic
from squid.core.sync import ReconciliationJob
from squid.core.worker_context import worker_execution
from squid.runtime import JobHandle

if TYPE_CHECKING:
    import squid.bot.app

logger = logging.getLogger(__name__)


class ReconciliationCog[BotT: squid.bot.app.RedstoneSquid](Cog):
    """Repair Discord views from durable database-triggered work."""

    def __init__(self, bot: BotT) -> None:
        self.bot = bot
        self._task: JobHandle | None = None

    @override
    async def cog_load(self) -> None:
        self._task = self.bot.background_tasks.start_periodic(
            self.process_reconciliation,
            name="discord-reconciliation",
            interval=15,
        )
        self.bot.post_refresh_job = self._task

    @override
    async def cog_unload(self) -> None:
        self.bot.post_refresh_job = None
        if self._task is not None:
            await self.bot.background_tasks.cancel(self._task)

    async def process_reconciliation(self, context: ActingContext) -> None:
        """Drain bounded Discord refresh work, stopping while the gateway is disconnected."""
        await self.bot.wait_until_ready()
        with trace_span("squid.background.reconciliation", {"squid.surface": TraceSurface.BACKGROUND_LOOP}):
            for _ in range(20):
                # The bot stays ready through a disconnect. Leave jobs unclaimed until it is back,
                # so an outage does not use up their attempts.
                if not self.bot.ws.open:
                    break
                jobs = await self.bot.open(context).discord_reconciliation.claim(limit=1)
                if not jobs:
                    break
                job = jobs[0]
                with worker_execution("discord-reconciliation", job.claim_token) as attempt:
                    await self._process_job(job, attempt)

    async def _process_job(self, job: ReconciliationJob, attempt: ActingContext) -> None:
        """Render one resource, then acknowledge the job only if that succeeded.

        Deletion needs no branch of its own: a renderer reports a vanished resource as
        wanting no posts, and the diff loop removes whatever is left.
        """
        try:
            if job.resource_kind.post_kind != "submission_draft":
                # Stop issuing Discord writes before the five-minute queue lease can expire.
                with anyio.fail_after(240):
                    await self.bot.post_reconciler.reconcile(
                        job.resource_kind.post_kind, job.source_key, job.generation
                    )
        except Exception as error:
            dead_lettered = await self.bot.open(attempt).discord_reconciliation.fail(job, error)
            if dead_lettered:
                logger.exception(
                    "Dead-lettered Discord reconciliation job after repeated failures",
                    extra={"resource_kind": job.resource_kind, "source_key": job.source_key, **work_lost()},
                )
            return
        self.bot.topic_publisher.publish(resource_topic(job.resource_kind.post_kind, job.source_key))
        await self.bot.open(attempt).discord_reconciliation.complete(job)


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    """Register the durable reconciliation worker."""
    await bot.add_cog(ReconciliationCog(bot))
