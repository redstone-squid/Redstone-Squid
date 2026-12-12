"""Handlers applying a closed vote session's outcome."""

from typing import Any, cast

import discord
import pytest
from whenever import Instant

from squid.bot.app import MessageLookup
from squid.bot.voting.event_handlers import DeleteVotedMessageHandler
from squid.core.builds.application import BuildService
from squid.core.events import DomainEvent
from squid.core.voting.application import VoteService
from squid.core.voting.domain import (
    BuildVoteTarget,
    DeleteLogVoteTarget,
    VoteKind,
    VoteSessionResult,
    VoteSessionSnapshot,
    VoteStatus,
    VoteTarget,
)
from squid.worker.events import ApplyBuildVoteOutcomeHandler
from squid_ui.ext.discord.testing import AsyncCallRecorder, MessageHarness
from tests.support.database import TEST_WORKER
from tests.support.discord import make_layout_bot
from tests.support.services import bot_application
from tests.support.voting import build_snapshot

pytestmark = [
    pytest.mark.parametrize("discord_worker_context", ["events.core.vote_session.closed"], indirect=True),
    pytest.mark.usefixtures("discord_worker_context"),
]

DELETE_TARGET = DeleteLogVoteTarget(message_id=7, channel_id=8, server_id=9)


def _snapshot(
    *,
    kind: VoteKind,
    status: VoteStatus = VoteStatus.CLOSED,
    result: VoteSessionResult = VoteSessionResult.APPROVED,
    target: VoteTarget = None,
) -> VoteSessionSnapshot:
    return build_snapshot(id=5, author_account_id=1, kind=kind, status=status, result=result, target=target)


def _event() -> DomainEvent:
    return DomainEvent(
        id=1,
        event_type="vote_session.closed",
        aggregate_kind="vote_session",
        aggregate_id=5,
        occurred_at=Instant.from_utc(2026, 8, 9),
        payload={"kind": "build", "result": "approved"},
    )


class VotesRecorder(VoteService):
    def __init__(self, snapshot: VoteSessionSnapshot | None) -> None:
        self.get_session = AsyncCallRecorder(result=snapshot)


class BuildsRecorder(BuildService):
    def __init__(self) -> None:
        self.approve = AsyncCallRecorder()
        self.reject = AsyncCallRecorder()


def _bot(snapshot: VoteSessionSnapshot | None) -> Any:
    return make_layout_bot(application=bot_application(votes=VotesRecorder(snapshot), builds=BuildsRecorder()))


@pytest.mark.parametrize(
    ("result", "expected"),
    [(VoteSessionResult.APPROVED, "approve"), (VoteSessionResult.DENIED, "reject")],
)
async def test_a_decided_build_vote_applies_its_outcome(result: VoteSessionResult, expected: str) -> None:
    bot = _bot(_snapshot(kind=VoteKind.BUILD, result=result, target=BuildVoteTarget(42, reviewed_revision=3)))

    await ApplyBuildVoteOutcomeHandler(bot.application.votes, bot.application.builds).handle(_event())

    getattr(bot.application.builds, expected).assert_awaited_once_with(
        42,
        operation="moderation",
        source="vote_outcome",
        reviewed_revision=3,
        correlation_kind="domain_event",
        correlation_id="1",
    )


@pytest.mark.parametrize("result", [VoteSessionResult.CANCELLED, VoteSessionResult.PENDING])
async def test_an_undecided_build_vote_leaves_the_build_alone(result: VoteSessionResult) -> None:
    bot = _bot(_snapshot(kind=VoteKind.BUILD, result=result, target=BuildVoteTarget(42, reviewed_revision=3)))

    await ApplyBuildVoteOutcomeHandler(bot.application.votes, bot.application.builds).handle(_event())

    bot.application.builds.approve.assert_not_awaited()
    bot.application.builds.reject.assert_not_awaited()


async def test_an_approved_delete_log_vote_deletes_its_target() -> None:
    message = MessageHarness()
    bot = _bot(_snapshot(kind=VoteKind.DELETE_LOG, target=DELETE_TARGET))
    bot.lookup_message = AsyncCallRecorder(result=MessageLookup(cast(discord.Message, message)))

    await DeleteVotedMessageHandler(bot).handle(_event(), context=TEST_WORKER)

    message.delete.assert_awaited_once()
    bot.lookup_message.assert_awaited_once_with(8, 7)


async def test_a_denied_delete_log_vote_deletes_nothing() -> None:
    bot = _bot(_snapshot(kind=VoteKind.DELETE_LOG, result=VoteSessionResult.DENIED, target=DELETE_TARGET))
    bot.lookup_message = AsyncCallRecorder()

    await DeleteVotedMessageHandler(bot).handle(_event(), context=TEST_WORKER)

    bot.lookup_message.assert_not_awaited()


async def test_an_inaccessible_delete_target_keeps_the_delivery_pending() -> None:
    bot = _bot(_snapshot(kind=VoteKind.DELETE_LOG, target=DELETE_TARGET))
    bot.lookup_message = AsyncCallRecorder(result=MessageLookup(None))

    with pytest.raises(RuntimeError, match="Cannot verify Discord message"):
        await DeleteVotedMessageHandler(bot).handle(_event(), context=TEST_WORKER)

    bot.lookup_message = AsyncCallRecorder(result=MessageLookup(None, gone=True))
    await DeleteVotedMessageHandler(bot).handle(_event(), context=TEST_WORKER)
