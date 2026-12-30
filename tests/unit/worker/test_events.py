"""Core event acknowledgement, retry, and polling behavior without a chat client."""

from collections.abc import Collection
from dataclasses import replace
from typing import cast, override

from whenever import Instant

from squid.config import WorkerConfig
from squid.core.actors import ActingContext
from squid.core.builds.application import BuildService
from squid.core.builds.application.embeddings import BuildEmbeddingService
from squid.core.builds.history import HistoryOperation
from squid.core.builds.models import Build
from squid.core.events import DomainEvent, DomainEventDelivery, DomainEventService, UnsupportedEventVersionError
from squid.core.events.dispatcher import DomainEventRunner
from squid.core.notifications import NotificationService
from squid.core.voting.application import VoteService
from squid.core.voting.domain import BuildVoteTarget, Thresholds, VoteSessionResult, VoteSessionSnapshot, VoteStatus
from squid.worker.events import (
    ApplyBuildVoteOutcomeHandler,
    Subscription,
    compile_handlers,
)
from tests.support.database import TEST_WORKER
from tests.support.voting import build_snapshot
from tests.unit.worker.fakes import SupervisorRecorder, make_worker, worker_application


class VoteRecorder(VoteService):
    def __init__(self, snapshot: VoteSessionSnapshot) -> None:
        self.snapshot = snapshot
        self.requested_ids: list[int] = []

    @override
    async def get_session(self, vote_session_id: int) -> VoteSessionSnapshot:
        self.requested_ids.append(vote_session_id)
        return self.snapshot


class BuildRecorder(BuildService):
    def __init__(self) -> None:
        self.confirmed: list[int] = []
        self.denied: list[int] = []

    @override
    async def approve(
        self,
        build_id: int,
        *,
        source: str,
        reviewed_revision: int | None = None,
        operation: HistoryOperation = "moderation",
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
    ) -> Build:
        self.confirmed.append(build_id)
        return cast(Build, object())

    @override
    async def reject(
        self,
        build_id: int,
        *,
        source: str,
        reviewed_revision: int | None = None,
        operation: HistoryOperation = "moderation",
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
        voter_reasons: Collection[str] = (),
    ) -> Build:
        self.denied.append(build_id)
        return cast(Build, object())


class EventRecorder(DomainEventService):
    def __init__(self, *deliveries: DomainEventDelivery) -> None:
        self.pending = list(deliveries)
        self.completed: list[DomainEventDelivery] = []
        self.failed: list[tuple[DomainEventDelivery, Exception]] = []
        self.rejected: list[tuple[DomainEventDelivery, Exception]] = []

    @override
    async def claim(self, consumer: str, limit: int = 20) -> tuple[DomainEventDelivery, ...]:
        claimed = tuple(delivery for delivery in self.pending if delivery.consumer == consumer)[:limit]
        self.pending = [delivery for delivery in self.pending if delivery not in claimed]
        return claimed

    @override
    async def complete(self, delivery: DomainEventDelivery) -> bool:
        self.completed.append(delivery)
        return True

    @override
    async def fail(self, delivery: DomainEventDelivery, error: Exception) -> bool:
        self.failed.append((delivery, error))
        return False

    @override
    async def reject(self, delivery: DomainEventDelivery, error: Exception) -> bool:
        self.rejected.append((delivery, error))
        return True


class EmbeddingRecorder(BuildEmbeddingService):
    def __init__(self) -> None:
        self.indexed: list[DomainEvent] = []

    @override
    async def handle(self, event: DomainEvent) -> None:
        self.indexed.append(event)


class NotificationRecorder(NotificationService):
    def __init__(self) -> None:
        self.materialized: list[DomainEvent] = []

    @override
    async def materialize(self, event: DomainEvent) -> None:
        self.materialized.append(event)


def _event() -> DomainEvent:
    return DomainEvent(
        id=1,
        event_type="vote_session.closed",
        aggregate_kind="vote_session",
        aggregate_id=7,
        occurred_at=Instant.now(),
    )


def _snapshot(result: VoteSessionResult) -> VoteSessionSnapshot:
    return build_snapshot(
        id=7,
        author_account_id=1,
        status=VoteStatus.CLOSED,
        result=result,
        thresholds=Thresholds(1, -1),
        messages=(),
        target=BuildVoteTarget(42, 1),
    )


async def test_apply_build_vote_outcome_names_no_chat_client() -> None:
    votes = VoteRecorder(_snapshot(VoteSessionResult.APPROVED))
    builds = BuildRecorder()
    handler = ApplyBuildVoteOutcomeHandler(votes, builds)

    await handler.handle(_event())

    assert builds.confirmed == [42]
    assert builds.denied == []


async def test_core_runner_retries_handler_failure() -> None:
    async def fail(event: DomainEvent, context: ActingContext) -> None:
        raise RuntimeError("boom")

    delivery = DomainEventDelivery(event=_event(), consumer="core", attempts=0, claimed_at=Instant.now())
    events = EventRecorder(delivery)
    handlers = compile_handlers("core", [Subscription("failing", "vote_session.closed", None, fail)])
    runner = DomainEventRunner(lambda _context: events, "core", handlers)

    await runner.process_batch(ActingContext.worker("test-worker"))

    assert len(events.failed) == 1
    assert events.failed[0][0] == delivery
    assert isinstance(events.failed[0][1], RuntimeError)
    assert events.completed == []


async def test_periodic_polls_route_supported_events_and_reject_unknown_versions() -> None:
    def claim(event_type: str, version: int) -> DomainEventDelivery:
        event = DomainEvent(event_type=event_type, aggregate_kind="build", aggregate_id=42, schema_version=version)
        return DomainEventDelivery(event=event, consumer="core", attempts=0, claimed_at=Instant.now())

    supported = [
        claim("build.submitted", 2),
        claim("build.confirmed", 3),
        claim("build.denied", 3),
        claim("record_run.published", 2),
        claim("submission_draft.editor_added", 1),
        claim("conversation.entry_added", 1),
    ]
    edited = claim("build.edited", 1)
    future = claim("build.confirmed", 4)
    embedding_claims = [replace(delivery, consumer="build_embeddings") for delivery in (supported[0], edited)]
    events = EventRecorder(*supported, edited, future, *embedding_claims)
    notifications = NotificationRecorder()
    embeddings = EmbeddingRecorder()
    supervisor = SupervisorRecorder()
    worker = make_worker(
        replace(worker_application(events=events, notifications=notifications), embeddings=embeddings),
        config=WorkerConfig(event_interval_seconds=7),
        supervisor=supervisor,
    )

    worker.start()
    periodic_poll = supervisor.job("core-domain-events")
    await periodic_poll.operation(TEST_WORKER)

    assert periodic_poll.interval == 7
    assert notifications.materialized == [delivery.event for delivery in supported]
    assert events.completed == [*supported, edited]  # Unrelated deliveries are acknowledged.
    assert events.failed == []
    [(rejected, error)] = events.rejected
    assert rejected == future
    assert isinstance(error, UnsupportedEventVersionError)

    await supervisor.job("build-embeddings").operation(TEST_WORKER)
    assert embeddings.indexed == [supported[0].event, edited.event]
    assert events.completed == [*supported, edited, *embedding_claims]
