"""The record recompute queue."""

from collections.abc import Callable, Sequence
from dataclasses import replace

from sqlalchemy import func, not_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.persistence.queue import ClaimedRowQueue, QueueSpec
from squid.core.records.application.inspection import RecomputeItem
from squid.core.records.application.ports import RecomputeLease
from squid.core.records.domain import BuildKind
from squid.core.records.domain.models import RecomputeTarget
from squid.core.records.models import RecordRecomputeQueueItem
from squid.core.records.timeline_models import TimelineTitle

RECORD_RECOMPUTE_QUEUE_SPEC = QueueSpec(
    name="record_recomputation",
    model=RecordRecomputeQueueItem,
    key=(RecordRecomputeQueueItem.id,),
    available_at=RecordRecomputeQueueItem.available_at,
    enqueued_at=RecordRecomputeQueueItem.enqueued_at,
    claimed_at=RecordRecomputeQueueItem.claimed_at,
    claim_token=RecordRecomputeQueueItem.claim_token,
    attempts=RecordRecomputeQueueItem.attempts,
    last_error=RecordRecomputeQueueItem.last_error,
    # Retry with backoff rather than abandoning a request: otherwise its published
    # records could stay stale indefinitely. A permanent error keeps retrying too.
)


class PostgresRecordQueue:
    """Recompute requests, merged by scope and claimed one build kind at a time."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session
        self._rows = ClaimedRowQueue(RECORD_RECOMPUTE_QUEUE_SPEC)

    async def enqueue(
        self,
        kind: BuildKind,
        target: RecomputeTarget,
        reason: str,
        *,
        record_id: int | None = None,
    ) -> None:
        """Queue work, merging it into a pending item with the same scope and resetting its claim."""
        match target:
            case RecomputeTarget.KIND:
                scope_key = kind.value
            case RecomputeTarget.RECORD:
                scope_key = f"{kind.value}:record:{record_id}"
            case _:
                scope_key = f"{kind.value}:{target.value}"
        statement = insert(RecordRecomputeQueueItem).values(
            scope_key=scope_key, build_kind=kind, target=target, record_id=record_id, reasons=[reason]
        )
        await self._active_session().execute(
            statement.on_conflict_do_update(
                index_elements=[RecordRecomputeQueueItem.scope_key],
                set_={
                    "reasons": func.jsonb_build_array(reason),
                    "enqueued_at": func.now(),
                    "available_at": func.now(),
                    "attempts": 0,
                    "claimed_at": None,
                    "claim_token": None,
                    "last_error": None,
                },
            )
        )

    async def request_record(self, record_id: int) -> bool:
        session = self._active_session()
        kind = await session.scalar(select(TimelineTitle.build_kind).where(TimelineTitle.id == record_id))
        if kind is None:
            return False
        await self.enqueue(BuildKind(kind), RecomputeTarget.RECORD, "requested", record_id=record_id)
        return True

    async def request_full(self, kinds: Sequence[BuildKind], *, target: RecomputeTarget) -> None:
        for kind in kinds:
            await self.enqueue(kind, target, "requested")

    async def claim(self, *, limit: int) -> RecomputeLease:
        """Claim ready items of one kind that no other worker is processing.

        The caller must commit the claims before computing. Expired claims become
        eligible again through the shared queue visibility timeout.
        """
        session = self._active_session()
        # Serialize claimers so two cannot both find a kind idle and claim it.
        await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("record-recompute-claim", 0))))
        queue = RecordRecomputeQueueItem
        busy = select(queue.build_kind).where(queue.claimed_at.is_not(None), not_(self._rows.reclaimable()))
        kind = await session.scalar(
            select(queue.build_kind)
            .where(self._rows.ready(), queue.build_kind.not_in(busy))
            .order_by(queue.available_at, queue.id)
            .limit(1)
        )
        if kind is None:
            return RecomputeLease(kind=None)
        rows = await self._rows.claim(limit=limit, where=(queue.build_kind == kind,), session=session)
        targets = {row.target for row in rows}
        return RecomputeLease(
            kind=kind,
            claim_tokens=tuple(self._rows.token_of(row) for row in rows),
            full=bool(targets & {RecomputeTarget.KIND, RecomputeTarget.BACKSTOP}),
            backstop=RecomputeTarget.BACKSTOP in targets,
            builds=frozenset(row.build_id for row in rows if row.build_id is not None),
            records=frozenset(row.record_id for row in rows if row.record_id is not None),
        )

    async def complete(self, lease: RecomputeLease) -> None:
        """Acknowledge only items whose claim tokens still match this lease.

        Enqueueing resets an item's claim; reclaiming gives it a new token. Either
        change prevents this acknowledgement from deleting the newer work.
        """
        await self._rows.complete_batch(lease.claim_tokens, session=self._active_session())

    async def fail(self, lease: RecomputeLease, error: str) -> None:
        """Release the failed leases this worker still owns for a later retry."""
        await self._rows.fail_batch(lease.claim_tokens, error=error, session=self._active_session())

    async def pending_builds(self, kind: BuildKind) -> frozenset[int]:
        builds = await self._active_session().scalars(
            select(RecordRecomputeQueueItem.build_id).where(
                RecordRecomputeQueueItem.build_kind == kind, RecordRecomputeQueueItem.build_id.is_not(None)
            )
        )
        return frozenset(build_id for build_id in builds if build_id is not None)

    async def list_items(self, *, selector: PageSelector, page_size: int) -> Page[RecomputeItem]:
        queue = RecordRecomputeQueueItem
        session = self._active_session()
        total = await session.scalar(select(func.count()).select_from(queue))
        page = await KeysetOrder("oldest", queue.enqueued_at, queue.id, descending=False).page(
            session, select(queue), selector, page_size=page_size, total=total or 0
        )
        return replace(
            page,
            items=tuple(
                RecomputeItem(
                    id=row.id,
                    kind=row.build_kind,
                    target=row.target,
                    build_id=row.build_id,
                    record_id=row.record_id,
                    reasons=tuple(row.reasons),
                    enqueued_at=row.enqueued_at.to_stdlib(),
                    attempts=row.attempts,
                    last_error=row.last_error,
                    claimed=row.claimed_at is not None,
                )
                for row in page.items
            ),
        )
