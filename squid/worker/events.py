"""Compile feature subscriptions for a worker event consumer."""

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol

from squid.core.actors import ActingContext
from squid.core.builds.application.embeddings import BuildEmbeddingService
from squid.core.builds.history import HistoryOperation
from squid.core.events import DomainEvent, UnsupportedEventVersionError
from squid.core.events.dispatcher import EventHandler
from squid.core.notifications import NotificationService
from squid.core.voting.domain import BuildEditVoteTarget, BuildVoteTarget, VoteSessionResult, VoteSessionSnapshot


@dataclass(frozen=True, slots=True)
class Subscription:
    """One reaction to an event. Use None for handlers that ignore the payload version."""

    handler_id: str
    event_type: str
    versions: frozenset[int] | None
    handle: EventHandler

    async def __call__(self, event: DomainEvent, context: ActingContext) -> None:
        if self.versions is not None and event.schema_version not in self.versions:
            msg = f"Unsupported {event.event_type} schema version {event.schema_version}"
            raise UnsupportedEventVersionError(msg)
        await self.handle(event, context)


def compile_handlers(consumer: str, subscriptions: Iterable[Subscription]) -> Mapping[str, tuple[EventHandler, ...]]:
    """Validate a consumer's routes before polling. Handlers run in declaration order."""
    if not consumer.strip():
        msg = "A consumer needs a name"
        raise ValueError(msg)
    groups: dict[str, dict[str, Subscription]] = {}
    for route in subscriptions:
        if not route.event_type.strip() or not route.handler_id.strip():
            msg = f"{consumer} needs a nonempty event type and handler ID for {route}"
            raise ValueError(msg)
        if route.versions is not None and (not route.versions or min(route.versions) < 1):
            msg = f"{consumer} needs positive schema versions for {route}"
            raise ValueError(msg)
        handlers = groups.setdefault(route.event_type, {})
        if previous := handlers.get(route.handler_id):
            msg = f"Duplicate {consumer} subscriptions: {previous} and {route}"
            raise ValueError(msg)
        handlers[route.handler_id] = route
    return MappingProxyType({event: tuple(handlers.values()) for event, handlers in groups.items()})


def notification_subscriptions(
    notifications: Callable[[ActingContext], NotificationService],
) -> tuple[Subscription, ...]:
    async def deliver(event: DomainEvent, context: ActingContext) -> None:
        await notifications(context).materialize(event)

    return (
        Subscription("notifications", "build.submitted", frozenset({1, 2}), deliver),
        Subscription("notifications", "build.confirmed", frozenset({1, 2, 3}), deliver),
        Subscription("notifications", "build.denied", frozenset({1, 2, 3}), deliver),
        Subscription("notifications", "record_alias.changed", frozenset({1}), deliver),
        Subscription("notifications", "record_run.published", frozenset({2}), deliver),
        Subscription("notifications", "credit_claim.resolved", frozenset({1}), deliver),
        Subscription("notifications", "submission_draft.editor_added", frozenset({1}), deliver),
        Subscription("notifications", "conversation.entry_added", frozenset({1}), deliver),
    )


def embedding_subscriptions(index: EventHandler) -> tuple[Subscription, ...]:
    return tuple(
        Subscription("embeddings", event_type, versions, index)
        for event_type, versions in BuildEmbeddingService.event_versions.items()
    )


def conversation_subscriptions(note_resubmission: EventHandler) -> tuple[Subscription, ...]:
    return (Subscription("conversations", "build.review_requested", frozenset({1}), note_resubmission),)


def vote_subscriptions(apply: EventHandler) -> tuple[Subscription, ...]:
    # Reload the authoritative decision from the session ID regardless of the payload.
    return (Subscription("vote-outcome", "vote_session.closed", None, apply),)


class VoteOutcomeReader(Protocol):
    """Read the authoritative state of a closed vote session."""

    async def get_session(self, vote_session_id: int) -> VoteSessionSnapshot | None: ...


class BuildStatusWriter(Protocol):
    """Apply the final moderation status of a build."""

    async def apply_reviewed_edit(
        self,
        target: BuildEditVoteTarget,
        *,
        author_account_id: int,
        vote_id: int,
    ) -> bool: ...

    async def approve(
        self,
        build_id: int,
        *,
        source: str,
        reviewed_revision: int | None = None,
        operation: HistoryOperation = "moderation",
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
    ) -> object: ...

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
    ) -> object: ...


class ApplyBuildVoteOutcomeHandler:
    """Apply a closed build vote's outcome without depending on Discord."""

    def __init__(self, votes: VoteOutcomeReader, builds: BuildStatusWriter) -> None:
        self._votes = votes
        self._builds = builds

    async def handle(self, event: DomainEvent) -> None:
        snapshot = await self._votes.get_session(event.aggregate_id)
        if snapshot is None or snapshot.is_open:
            return
        if isinstance(snapshot.target, BuildEditVoteTarget):
            if snapshot.result is VoteSessionResult.APPROVED:
                await self._builds.apply_reviewed_edit(
                    snapshot.target, author_account_id=snapshot.author_account_id, vote_id=snapshot.id
                )
            return
        if not isinstance(snapshot.target, BuildVoteTarget) or snapshot.target.reviewed_revision is None:
            return
        if snapshot.result is VoteSessionResult.APPROVED:
            await self._builds.approve(
                snapshot.target.build_id,
                operation="moderation",
                source="vote_outcome",
                reviewed_revision=snapshot.target.reviewed_revision,
                correlation_kind="domain_event",
                correlation_id=str(event.id),
            )
        elif snapshot.result is VoteSessionResult.DENIED:
            await self._builds.reject(
                snapshot.target.build_id,
                operation="moderation",
                source="vote_outcome",
                reviewed_revision=snapshot.target.reviewed_revision,
                correlation_kind="domain_event",
                correlation_id=str(event.id),
                voter_reasons=tuple(snapshot.denial_reasons()),
            )
