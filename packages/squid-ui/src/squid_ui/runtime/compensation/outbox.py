"""Compensation persistence and transactional admission before external dispatch."""

import logging
from collections import OrderedDict
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

from squid_reactivity.transactions import (
    ExceptionReport,
    TransactionParticipant,
    TransactionView,
    enlist,
    fresh_transaction,
)
from squid_ui.runtime.compensation.model import (
    CompensationClaim,
    CompensationIntent,
    CompensationRecord,
    CompensationRetryPolicy,
    CompensationStatus,
)

logger = logging.getLogger(__name__)


class CompensationOutbox(Protocol):
    """Application-owned persistence and deduplication for compensation intents."""

    async def claim(self, intent: CompensationIntent, retry: CompensationRetryPolicy) -> CompensationClaim: ...

    async def update(
        self,
        intent: CompensationIntent,
        status: CompensationStatus,
        error: ExceptionReport | None = None,
    ) -> None: ...


@runtime_checkable
class TransactionalCompensationOutbox(CompensationOutbox, Protocol):
    """An outbox that saves an intent when the action requesting compensation commits.

    The participant joins that action's reactive transaction. If the transaction
    rolls back, neither its intent nor its action record is published, and history
    does not start the external undo work.
    """

    def participant(self, intent: CompensationIntent) -> TransactionParticipant[CompensationRecord | None]: ...


async def claim_intent(
    outbox: CompensationOutbox, intent: CompensationIntent, retry: CompensationRetryPolicy, *, name: str
) -> CompensationClaim:
    """Commit a transactional outbox's intent before asking whether external work should run."""
    with fresh_transaction(transaction_context=intent.transaction_context(name)):
        if isinstance(outbox, TransactionalCompensationOutbox):
            joined = enlist((outbox, intent.idempotency_key), lambda: outbox.participant(intent))
            assert joined is not None
    return await outbox.claim(intent, retry)


SETTLED_COMPENSATIONS = frozenset(
    {
        CompensationStatus.EXTERNAL_SUCCEEDED,
        CompensationStatus.REVERTED,
        CompensationStatus.NEEDS_RECONCILIATION,
    }
)
"""The statuses that answer "has this compensation already happened?" with yes.

A record in one of these is the outbox's entire reason to exist. Forgetting one turns the next
claim into a second execution of an external effect that already ran.
"""


class MemoryCompensationOutbox:
    """Bounded in-memory compensation records for tests or one-process use.

    Records deduplicate completed external effects while retained. Claims for unfinished
    records count as new attempts; this is not an exclusive worker claim. Updates move
    records to the newest position, and overflow evicts the least recently written one,
    including an in-flight record. dropped_records counts only evicted settled records.

    Restoring records can simulate a restart. Durable deduplication requires an
    application-owned outbox and an idempotent external operation.
    """

    def __init__(self, *, limit: int = 100, records: Iterable[CompensationRecord] = ()) -> None:
        if limit < 1:
            message = "a compensation outbox needs room for at least one record"
            raise ValueError(message)
        self.limit = limit
        self._records: OrderedDict[str, CompensationRecord] = OrderedDict()
        self._dropped = 0
        for record in records:
            self._put(record)

    @property
    def records(self) -> tuple[CompensationRecord, ...]:
        return tuple(self._records.values())

    @property
    def dropped_records(self) -> int:
        """How many settled answers the bound has discarded, each one a possible repeat."""
        return self._dropped

    async def claim(self, intent: CompensationIntent, retry: CompensationRetryPolicy) -> CompensationClaim:
        existing = self._records.get(intent.idempotency_key)
        if existing is not None and existing.status in SETTLED_COMPENSATIONS:
            return CompensationClaim(dispatch=False, attempts=existing.attempts, status=existing.status)
        attempts = 1 if existing is None else existing.attempts + 1
        if retry.max_attempts is not None and attempts > retry.max_attempts:
            return CompensationClaim(
                dispatch=False,
                attempts=existing.attempts if existing is not None else 0,
                status=CompensationStatus.FAILED,
            )
        self._put(CompensationRecord(intent, CompensationStatus.REVERTING, attempts, datetime.now(UTC)))
        return CompensationClaim(dispatch=True, attempts=attempts, status=CompensationStatus.REVERTING)

    async def update(
        self,
        intent: CompensationIntent,
        status: CompensationStatus,
        error: ExceptionReport | None = None,
    ) -> None:
        existing = self._records.get(intent.idempotency_key)
        # One is a floor, not a count, for a key the bound already forgot: the attempt being
        # reported is evidence of at least itself, and nothing here remembers the rest. The
        # status is what callers act on, and that is carried exactly.
        attempts = 1 if existing is None else existing.attempts
        self._put(CompensationRecord(intent, status, attempts, datetime.now(UTC), error))

    def participant(self, intent: CompensationIntent) -> _CompensationIntentParticipant:
        """Stage first-seen intent persistence in the same local commit as its action record."""
        return _CompensationIntentParticipant(self, intent)

    def _put(self, record: CompensationRecord) -> None:
        self._records.pop(record.intent.idempotency_key, None)
        self._records[record.intent.idempotency_key] = record
        while len(self._records) > self.limit:
            # Evict by last write, not status; neither settled nor in-flight records are pinned.
            key, evicted = self._records.popitem(last=False)
            if evicted.status in SETTLED_COMPENSATIONS:
                self._dropped += 1
                logger.warning(
                    "compensation outbox is full at %d records and forgot a settled one (%s, %s); "
                    "a later claim for that key will dispatch its external effect again",
                    self.limit,
                    key,
                    evicted.status.value,
                )


class _CompensationIntentParticipant:
    """Reference participant that installs a first compensation intent at the commit point."""

    def __init__(self, outbox: MemoryCompensationOutbox, intent: CompensationIntent) -> None:
        self.outbox = outbox
        self.intent = intent

    def prepare(self, view: TransactionView) -> CompensationRecord | None:
        if self.intent.idempotency_key in self.outbox._records:
            return None
        return CompensationRecord(self.intent, CompensationStatus.REVERTING, 0, datetime.now(UTC))

    def apply(self, prepared: CompensationRecord | None) -> None:
        if prepared is not None:
            self.outbox._put(prepared)

    def describe_change(self, prepared: CompensationRecord | None) -> None:
        return None

    def abort(self, prepared: CompensationRecord | None, cause: BaseException) -> None:
        return None

    def finalize(self, prepared: CompensationRecord | None) -> None:
        return None
