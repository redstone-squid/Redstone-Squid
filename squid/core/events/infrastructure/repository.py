"""PostgreSQL domain-event delivery adapter."""

from collections.abc import Callable

from sqlalchemy import ColumnElement, func, join, literal, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.events.application import DomainEventDelivery
from squid.core.events.models import DomainEvent, DomainEventConsumer, DomainEventDeliveryRecord
from squid.core.persistence.queue import ClaimedRowQueue, QueueHealthShape, QueueSpec
from squid.core.unit_of_work import EventFact


async def publish_domain_event(session: AsyncSession, event: EventFact) -> None:
    """Append the fact and create consumer deliveries in the active transaction."""
    await session.execute(
        select(
            func.public.publish_domain_event(
                event.event_type,
                event.schema_version,
                event.aggregate_kind,
                event.aggregate_id,
                literal(event.payload(), type_=JSONB),
            )
        )
    )


DOMAIN_EVENT_DELIVERY_SPEC = QueueSpec(
    name="domain_events",
    model=DomainEventDeliveryRecord,
    key=(DomainEventDeliveryRecord.event_id, DomainEventDeliveryRecord.consumer),
    available_at=DomainEventDeliveryRecord.available_at,
    claimed_at=DomainEventDeliveryRecord.claimed_at,
    claim_token=DomainEventDeliveryRecord.claim_token,
    attempts=DomainEventDeliveryRecord.attempts,
    last_error=DomainEventDeliveryRecord.last_error,
    dead_at=DomainEventDeliveryRecord.dead_at,
    health=QueueHealthShape(
        # Deliveries are counted per registered consumer through an outer join, so a
        # consumer with no outstanding rows reports zero rather than disappearing
        # from the metric entirely.
        label=literal("domain_events.").concat(DomainEventConsumer.name),
        source=join(
            DomainEventConsumer,
            DomainEventDeliveryRecord,
            DomainEventDeliveryRecord.consumer == DomainEventConsumer.name,
            isouter=True,
        ),
        group_by=(DomainEventConsumer.name,),
        counted=DomainEventDeliveryRecord.event_id,
    ),
)
"""Queue mapping for per-consumer event deliveries.

Health metrics include every registered consumer, even those with no pending
rows. Claim counts track worker takeovers separately from recorded failures.
"""


class PostgresDomainEventRepository:
    """Lease event deliveries in the caller's transaction.

    Each claim receives a new token. Acknowledgements must match that token so a
    worker whose lease was reclaimed cannot remove or update the new claim.
    The caller must commit changes made by these methods.
    """

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session
        self._queue = ClaimedRowQueue(DOMAIN_EVENT_DELIVERY_SPEC)

    async def claim(self, *, consumer: str, limit: int) -> tuple[DomainEventDelivery, ...]:
        session = self._active_session()
        deliveries = await self._queue.claim(
            limit=limit,
            where=(DomainEventDeliveryRecord.consumer == consumer,),
            session=session,
        )
        if not deliveries:
            return ()
        events = {
            event.id: event
            for event in (
                await session.scalars(
                    select(DomainEvent).where(DomainEvent.id.in_([delivery.event_id for delivery in deliveries]))
                )
            ).all()
        }
        return tuple(
            _delivery(delivery, event)
            for delivery in deliveries
            if (event := events.get(delivery.event_id)) is not None
        )

    async def complete(self, delivery: DomainEventDelivery) -> bool:
        self._active_session()
        if delivery.claim_token is None:
            return False
        outcome = await self._queue.complete(_identity(delivery), delivery.claim_token, session=self._active_session())
        return outcome.applied

    async def fail(self, delivery: DomainEventDelivery, error: str, *, max_attempts: int) -> bool:
        self._active_session()
        if delivery.claim_token is None:
            return False
        outcome = await self._queue.fail(
            _identity(delivery),
            delivery.claim_token,
            attempts=delivery.attempts,
            error=error,
            max_attempts=max_attempts,
            session=self._active_session(),
        )
        return outcome.dead_lettered

    async def reject(self, delivery: DomainEventDelivery, error: str) -> bool:
        """Dead-letter a delivery this consumer will never accept."""
        self._active_session()
        if delivery.claim_token is None:
            return False
        outcome = await self._queue.fail(
            _identity(delivery),
            delivery.claim_token,
            attempts=delivery.attempts,
            error=error,
            max_attempts=None,
            terminal=True,
            session=self._active_session(),
        )
        return outcome.dead_lettered


def _delivery(record: DomainEventDeliveryRecord, event: DomainEvent) -> DomainEventDelivery:
    assert record.claimed_at is not None and record.claim_token is not None
    return DomainEventDelivery(
        event=event,
        consumer=record.consumer,
        attempts=record.attempts,
        claimed_at=record.claimed_at,
        claim_token=record.claim_token,
    )


def _identity(delivery: DomainEventDelivery) -> tuple[ColumnElement[bool], ...]:
    """Select one event and consumer; the queue helper separately checks its claim token."""
    return (
        DomainEventDeliveryRecord.event_id == delivery.event.id,
        DomainEventDeliveryRecord.consumer == delivery.consumer,
    )
