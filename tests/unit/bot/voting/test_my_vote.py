"""My vote, the private view of a ballot on an anonymous card."""

from dataclasses import replace
from typing import Any, cast, override
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import squid_ui.ext.discord as sd
from squid.bot.routes import AppRequest
from squid.bot.voting import controls
from squid.bot.voting.controls import my_vote, withdraw_vote
from squid.core.actors import ActingContext, UserActor
from squid.core.voting.application import VoteService
from squid.core.voting.domain import CastVoteResult, Voter, VoteSelection, VoteSessionSnapshot
from squid_ui.ext.discord.testing import InteractionHarness, MessageHarness
from tests.support.discord import make_layout_bot
from tests.support.services import bot_application
from tests.support.voting import build_snapshot

USER_ID = 42
ACCOUNT_ID = 7


class VoteRecorder(VoteService):
    def __init__(self, snapshot: VoteSessionSnapshot) -> None:
        self.snapshot = snapshot
        self.cleared: list[UserActor] = []

    @override
    async def get_session(self, vote_session_id: int, *, context: ActingContext) -> VoteSessionSnapshot | None:
        return self.snapshot

    @override
    async def get_session_for_message(self, message_id: int, *, context: ActingContext) -> VoteSessionSnapshot | None:
        return self.snapshot

    @override
    async def clear_vote(self, vote_session_id: int, *, context: ActingContext) -> CastVoteResult:
        self.cleared.append(context.effective.require_user())
        return CastVoteResult(replace(self.snapshot, selections=()))


def ballot(voter: Voter) -> VoteSelection:
    return VoteSelection(voter, 10, "approve", "👍", 1)


async def click(
    monkeypatch: pytest.MonkeyPatch,
    handler: Any,
    votes: VoteRecorder,
    *,
    account_id: int | None = ACCOUNT_ID,
    **path: Any,
) -> InteractionHarness:
    async def resolve_actor(bot: Any, member: discord.Member, *, account_id: int | None) -> UserActor:
        return UserActor(account_id=account_id, discord_user_id=member.id, guild_id=10)

    monkeypatch.setattr(controls, "resolve_actor", resolve_actor)
    interaction = InteractionHarness(USER_ID, message_id=100)
    member = MagicMock(spec=discord.Member)
    member.id = USER_ID
    interaction.user = member
    interaction.client = make_layout_bot(
        services=bot_application(votes=votes),
        account_ids=MagicMock(resolve=AsyncMock(return_value=account_id)),
        refresh_posts=AsyncMock(),
    )
    interaction.followup.send.result = MessageHarness(message_id=999)
    await handler(cast(AppRequest, await sd.request(cast(Any, interaction))), **path)
    return interaction


def reply(interaction: InteractionHarness) -> tuple[str, list[str]]:
    """The private reply's text and the custom ids of its controls."""
    (send,) = interaction.sends
    assert send.kwargs.get("ephemeral") is True
    children = list(send.kwargs["view"].walk_children())
    text = "\n".join(child.content for child in children if isinstance(child, discord.ui.TextDisplay))
    return text, [custom_id for child in children if (custom_id := getattr(child, "custom_id", None))]


async def test_my_vote_names_the_ballot_and_offers_to_withdraw_it(monkeypatch: pytest.MonkeyPatch) -> None:
    votes = VoteRecorder(build_snapshot(selections=(ballot(Voter.account(ACCOUNT_ID)),)))

    text, custom_ids = reply(await click(monkeypatch, my_vote, votes))

    assert "You voted 👍 **accept**." in text
    assert custom_ids == ["ui:/votes/12/withdraw"]


async def test_my_vote_without_a_ballot_says_how_to_vote(monkeypatch: pytest.MonkeyPatch) -> None:
    text, custom_ids = reply(await click(monkeypatch, my_vote, VoteRecorder(build_snapshot())))

    assert "You have not voted on this." in text
    assert custom_ids == []


async def test_withdraw_clears_the_ballot_and_refreshes_the_cards(monkeypatch: pytest.MonkeyPatch) -> None:
    votes = VoteRecorder(build_snapshot(selections=(ballot(Voter.account(ACCOUNT_ID)),)))

    interaction = await click(monkeypatch, withdraw_vote, votes, vote_session_id=12)

    assert [actor.account_id for actor in votes.cleared] == [ACCOUNT_ID]
    interaction.client.refresh_posts.assert_awaited_once_with("vote_session", "12")
    assert "Your vote was withdrawn." in reply(interaction)[0]


async def test_withdraw_reaches_a_ballot_cast_before_the_account_existed(monkeypatch: pytest.MonkeyPatch) -> None:
    votes = VoteRecorder(build_snapshot(selections=(ballot(Voter.discord(USER_ID)),)))

    await click(monkeypatch, withdraw_vote, votes, vote_session_id=12)

    assert [(actor.account_id, actor.discord_user_id) for actor in votes.cleared] == [(None, USER_ID)]
