"""Database health metrics for the queues registered below.

Each query uses its queue's claim specification so readiness counts include the
same retry delays, visibility timeouts, and terminal states as claiming work.
"""

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, extract, func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.actors import ActingContext
from squid.core.door_ranges.infrastructure.repository import RANGE_RECOMPUTE_QUEUE_SPEC
from squid.core.events.infrastructure.repository import DOMAIN_EVENT_DELIVERY_SPEC
from squid.core.notifications.infrastructure.repository import NOTIFICATION_DELIVERY_QUEUE_SPEC
from squid.core.observability import record_gauge
from squid.core.persistence.queue import VISIBILITY_TIMEOUT, ClaimedRowQueue, QueueSpec
from squid.core.records.infrastructure.queue import RECORD_RECOMPUTE_QUEUE_SPEC
from squid.core.records.models import RecordRecomputeQueueItem
from squid.core.schematics.infrastructure.jobs import SCHEMATIC_JOB_SPEC
from squid.core.schematics.infrastructure.render_jobs import SCHEMATIC_RENDER_QUEUE_SPEC
from squid.core.search.infrastructure.coverage import missing_current_records, pending_record_requests
from squid.core.search.infrastructure.embeddings import SEARCH_EMBEDDING_QUEUE_SPEC
from squid.core.search.infrastructure.projection import SEARCH_PROJECTION_QUEUE_SPEC
from squid.core.sync.infrastructure.repository import DISCORD_SYNC_QUEUE_SPEC
from squid.core.worker_context import worker_scope

logger = logging.getLogger(__name__)

VISIBILITY_TIMEOUT_SECONDS = int(VISIBILITY_TIMEOUT.total_seconds())

QUEUE_SPECS: tuple[QueueSpec[Any], ...] = (
    DISCORD_SYNC_QUEUE_SPEC,
    DOMAIN_EVENT_DELIVERY_SPEC,
    NOTIFICATION_DELIVERY_QUEUE_SPEC,
    RECORD_RECOMPUTE_QUEUE_SPEC,
    RANGE_RECOMPUTE_QUEUE_SPEC,
    SCHEMATIC_JOB_SPEC,
    SCHEMATIC_RENDER_QUEUE_SPEC,
    SEARCH_EMBEDDING_QUEUE_SPEC,
    SEARCH_PROJECTION_QUEUE_SPEC,
)
"""Queues sampled by this monitor through the shared claim protocol."""


def _queue_health_select(spec: QueueSpec[Any]) -> Select[str, int, int, int, int]:
    """Count one queue's ready, in-flight and dead rows, and its oldest ready age."""
    queue = ClaimedRowQueue(spec)
    ready = queue.ready()
    claimed_at = spec.claimed_at
    in_flight_conditions = [
        claimed_at.is_not(None),
        claimed_at >= func.now() - VISIBILITY_TIMEOUT,
    ]
    if spec.dead_at is not None:
        in_flight_conditions.append(spec.dead_at.is_(None))
    if spec.pending is not None:
        in_flight_conditions.append(spec.pending)

    shape = spec.health
    # Domain events count per registered consumer through an outer join, so a
    # consumer with no outstanding rows still reports zero instead of vanishing.
    counted = shape.counted if shape is not None and shape.counted is not None else literal(1)
    label = shape.label if shape is not None else literal(spec.name)

    statement = select(
        label.label("queue"),
        func.count(counted).filter(ready).label("ready"),
        func.count(counted).filter(*in_flight_conditions).label("in_flight"),
        (
            func.count(counted).filter(spec.dead_at.is_not(None))
            if spec.dead_at is not None
            # A queue with no dead-letter state reports a constant zero rather than
            # dropping the series, so the gauge stays comparable across queues.
            else literal(0)
        ).label("dead_letters"),
        extract("epoch", func.now() - func.min(spec.available_at).filter(ready)).label("oldest_ready_age"),
    )
    if shape is not None:
        statement = statement.select_from(shape.source).group_by(*shape.group_by)
    else:
        statement = statement.select_from(spec.model)
    return statement


QUEUE_HEALTH_STATEMENT = union_all(*(_queue_health_select(spec) for spec in QUEUE_SPECS))
"""One read-only query covering the registered queue specifications."""


@dataclass(frozen=True, slots=True)
class QueueHealthSnapshot:
    """Counts and waiting age for one queue label.

    `oldest_ready_age` is seconds since the earliest ready row's `available_at`,
    or zero when no row is ready. It measures availability age, not total time
    since enqueueing.
    """

    queue: str
    ready: int
    in_flight: int
    dead_letters: int
    oldest_ready_age: float


class PostgresQueueHealthMonitor:
    """Sample queue activity and record search coverage."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._record_recompute_stalled = False

    async def record(self, *, context: ActingContext) -> None:
        with worker_scope(context):
            async with self._session_factory() as session:
                rows = (await session.execute(QUEUE_HEALTH_STATEMENT)).mappings().all()
                pending = pending_record_requests.subquery()
                missing, age = (
                    await session.execute(
                        select(
                            select(func.count()).select_from(missing_current_records.subquery()).scalar_subquery(),
                            extract("epoch", func.now() - func.min(pending.c.enqueued_at)),
                        )
                    )
                ).one()
                record_age, record_attempts = (
                    await session.execute(
                        select(
                            extract("epoch", func.now() - func.min(RecordRecomputeQueueItem.enqueued_at)),
                            func.max(RecordRecomputeQueueItem.attempts),
                        )
                    )
                ).one()
            oldest_pending = float(record_age or 0)
            max_attempts = int(record_attempts or 0)
            record_gauge("squid.records.oldest_pending_recompute_age", oldest_pending)
            record_gauge("squid.records.pending_recompute_max_attempts", max_attempts)
            stalled = oldest_pending >= 3600 or max_attempts >= 3
            if stalled and not self._record_recompute_stalled:
                logger.warning(
                    "Record refresh queue is stalled (oldest pending %.0fs, max attempts %d)",
                    oldest_pending,
                    max_attempts,
                )
            self._record_recompute_stalled = stalled
            record_gauge("squid.search.missing_current_records", missing)
            record_gauge("squid.search.oldest_pending_record_age", float(age or 0))
            for row in rows:
                emit_queue_health(
                    QueueHealthSnapshot(
                        queue=str(row["queue"]),
                        ready=int(row["ready"]),
                        in_flight=int(row["in_flight"]),
                        dead_letters=int(row["dead_letters"]),
                        oldest_ready_age=float(row["oldest_ready_age"] or 0.0),
                    )
                )


def emit_queue_health(snapshot: QueueHealthSnapshot) -> None:
    """Export the snapshot as OpenTelemetry gauges labeled by queue."""
    attributes = {"squid.queue.name": snapshot.queue}
    record_gauge("squid.queue.ready", snapshot.ready, attributes=attributes)
    record_gauge("squid.queue.in_flight", snapshot.in_flight, attributes=attributes)
    record_gauge("squid.queue.dead_letters", snapshot.dead_letters, attributes=attributes)
    record_gauge("squid.queue.oldest_ready_age", snapshot.oldest_ready_age, attributes=attributes)
