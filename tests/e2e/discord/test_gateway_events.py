"""Exercise message and reaction listeners through simulated Discord gateway events."""

from collections.abc import Sequence
from dataclasses import replace
from functools import partial
from types import SimpleNamespace

import discord
import pytest

from squid.bot.events.spec import extension as events_extension
from squid.bot.starboard.debounce import EntryDebouncer
from squid.bot.starboard.spec import extension as starboard_extension
from squid.bot.voting.spec import extension as vote_extension
from squid.core.accounts.domain import PrivacyNoticeReceipt
from squid.core.actors import Actor
from squid.core.permissions.domain.catalogue import VOTE_POLL_CREATE
from squid.core.posts.domain import StarboardEntryKey
from squid.core.starboard.application.services import StarboardVoteResult
from squid.core.voting.domain import (
    CastVoteResult,
    VoteMessage,
    Voter,
    VoteSelection,
    VoteSessionSnapshot,
    VoteStatus,
    VoteVisibility,
)
from squid.core.worker_context import worker_execution
from squid_ui.ext.discord.testing import AsyncCallRecorder
from tests.e2e.discord.community_services import Boards, CommunityVotes, EmptyDomainEvents, ObservedMessages
from tests.e2e.discord.environment import allow_idle_reaction_workers, command_environment, displayed_text
from tests.e2e.discord.workspace_services import staff_permissions
from tests.support.accounts import FakeAccountRepository, InMemoryAccountService
from tests.support.posts import FakePosts
from tests.support.services import bot_application
from tests.support.voting import poll_snapshot


async def test_message_edit_and_delete_reach_tracking_and_starboard(monkeypatch: pytest.MonkeyPatch) -> None:
    messages, boards = ObservedMessages(), Boards()
    edit = AsyncCallRecorder(result=True)
    delete = AsyncCallRecorder(result=True)
    edited_origin = AsyncCallRecorder(result=())
    delete_origin = AsyncCallRecorder(result=())
    monkeypatch.setattr(messages, "record_edit", edit)
    monkeypatch.setattr(messages, "mark_deleted", delete)
    monkeypatch.setattr(boards, "entries_linking_edits", edited_origin)
    monkeypatch.setattr(boards, "mark_origin_deleted", delete_origin)
    application = bot_application(messages=messages, starboards=boards)
    async with command_environment("squid.bot.messages_cog", starboard_extension, application=application) as (_, env):
        channel = env.guild.create_text_channel("builds")
        builder = env.guild.add_member(env.create_user("builder"))
        message = await builder.send(channel, "Original dimensions")

        await builder.edit(message, "Corrected dimensions")
        edit.assert_awaited_once_with(message.id, "Corrected dimensions")
        edited_origin.assert_awaited_once_with(message.id)

        await builder.delete(message)
        delete.assert_awaited_once_with(message.id)
        delete_origin.assert_awaited_once_with(message.id)


@pytest.mark.parametrize("visibility", [VoteVisibility.VISIBLE_LIVE, VoteVisibility.ANONYMOUS_LIVE])
async def test_a_poll_takes_votes_until_its_author_confirms_closing_it(
    monkeypatch: pytest.MonkeyPatch, visibility: VoteVisibility
) -> None:
    """Members react to a poll that names its voters, and press buttons on an anonymous one."""
    accounts, votes, posts = FakeAccountRepository(), CommunityVotes(), FakePosts()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        permissions=staff_permissions(VOTE_POLL_CREATE),
        votes=votes,
        posts=posts,
        messages=ObservedMessages(),
        domain_events=EmptyDomainEvents(),
    )
    async with command_environment(
        events_extension, vote_extension, "squid.bot.message_actions", application=application
    ) as (bot, env):
        allow_idle_reaction_workers(bot, env, monkeypatch)
        channel = env.guild.create_text_channel("voting")
        staff = env.guild.create_role("staff", permissions=discord.Permissions(manage_guild=True))
        author = env.guild.add_member(env.create_user("author"), roles=[staff])
        voter = env.guild.add_member(env.create_user("voter"))
        accounts.seed_account(author.id, account_id=17, consent=PrivacyNoticeReceipt.grant_current())
        accounts.seed_account(voter.id, account_id=18, consent=PrivacyNoticeReceipt.grant_current())

        composer = await author.slash(channel, "poll", question="Ready?", results=visibility.value)
        assert composer.response is not None
        await author.click(composer.response.message, label="Post poll")
        (creation,) = votes.poll_creations.records
        assert creation.kwargs["visibility"] is visibility
        session = poll_snapshot(
            id=42,
            author_account_id=17,
            guild_id=env.guild.id,
            visibility=visibility,
            menu=creation.kwargs["menu"],
            messages=(),
        )

        assert session.poll is not None
        session = replace(
            session,
            poll=replace(
                session.poll,
                publication_channel_id=creation.kwargs["publication_channel_id"],
                publication_guild_id=env.guild.id,
            ),
        )
        monkeypatch.setattr(votes, "get_session", AsyncCallRecorder(callback=lambda session_id: session))
        with worker_execution("discord-reconciliation"):
            await bot.post_reconciler.reconcile("vote_session", str(session.id), 1)
        (card,) = channel.history()
        assert posts.posts[card.id].channel_id == channel.id
        session = replace(session, messages=(VoteMessage(card.id, channel.id, env.guild.id),))

        async def session_for_message(message_id: int) -> VoteSessionSnapshot | None:
            return session if message_id == card.id else None

        monkeypatch.setattr(votes, "get_session_for_message", session_for_message)

        def cast(session_id: int, option_id: str, *, toggle: bool, emoji: str) -> CastVoteResult:
            nonlocal session
            assert session_id == session.id
            actor = votes.acting_actor().require_user()
            previous = session.selections_for(Voter.of(actor))
            selections = (
                () if toggle and previous else (VoteSelection(Voter.of(actor), actor.guild_id, option_id, emoji, 1),)
            )
            session = replace(session, selections=selections)
            return CastVoteResult(session)

        cast_vote = AsyncCallRecorder(callback=cast)
        monkeypatch.setattr(votes, "cast_vote", cast_vote)
        monkeypatch.setattr(
            votes,
            "open_session_id_for_message",
            AsyncCallRecorder(callback=lambda message_id: session.id if message_id == card.id else None),
        )

        async def choose(session_id: int, option_ids: Sequence[str]) -> CastVoteResult:
            nonlocal session
            actor = votes.acting_actor().require_user()
            session = replace(
                session,
                selections=tuple(
                    VoteSelection(Voter.of(actor), actor.guild_id, option_id, None, 1) for option_id in option_ids
                ),
            )
            return CastVoteResult(session)

        async def clear(session_id: int) -> CastVoteResult:
            nonlocal session
            session = replace(session, selections=())
            return CastVoteResult(session)

        monkeypatch.setattr(votes, "choose", choose)
        monkeypatch.setattr(votes, "clear_vote", clear)

        confirmation = None
        if visibility is VoteVisibility.VISIBLE_LIVE:
            await voter.react(card, "👍")
        else:
            confirmation = (await voter.click(card, label="Yes")).response
        (selection,) = session.selections_for(Voter.account(18))
        assert (selection.guild_id, selection.option_id) == (env.guild.id, "1")
        actions = await voter.context_menu(channel, "Squid actions", card)
        assert actions.response is not None
        if visibility is VoteVisibility.VISIBLE_LIVE:
            voters = await voter.click(actions.response.message, label="See all voters")
            assert voters.response is not None
            assert any(f"<@{voter.id}>" in line for line in displayed_text(voters.response.message))
        else:
            assert any("nothing you can do" in line for line in displayed_text(actions.response.message))

        if confirmation is None:
            await voter.unreact(card, "👍")
        else:
            await voter.click(confirmation.message, label="Withdraw vote")
        assert session.selections_for(Voter.account(18)) == ()

        async def close(session_id: int, **_: object) -> CastVoteResult:
            nonlocal session
            assert (session_id, votes.acting_actor().require_account_id()) == (session.id, 17)
            session = replace(session, status=VoteStatus.CLOSED)
            return CastVoteResult(session, just_closed=True)

        monkeypatch.setattr(votes, "close", close)
        await voter.click(card, label="Manage poll")
        actions = await author.context_menu(channel, "Squid actions", card)
        assert actions.response is not None
        manage = await author.click(actions.response.message, label="Manage poll")
        assert manage.response is not None
        await author.click(manage.response.message, label="Close now")
        assert session.is_open
        await author.click(manage.response.message, label="Close poll")
        assert not session.is_open


async def test_starring_a_message_or_its_starboard_post_records_and_withdraws_a_vote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("squid.bot.starboard.debounce.EntryDebouncer", partial(EntryDebouncer, delay=0))
    boards, posts = Boards(), FakePosts()
    voters: list[Actor] = []
    record = AsyncCallRecorder(callback=lambda *_, **__: (voters.append(boards.acting_actor()), record.result)[1])
    withdraw = AsyncCallRecorder(
        callback=lambda message_id, _: (
            voters.append(boards.acting_actor()),
            withdraw.result if message_id == message.id else (),
        )[1]
    )
    pending = AsyncCallRecorder()
    monkeypatch.setattr(boards, "record_vote", record)
    monkeypatch.setattr(boards, "withdraw_vote", withdraw)
    monkeypatch.setattr(boards, "relevant_emojis", AsyncCallRecorder(callback=lambda guild_id: {"⭐"}))
    async with command_environment(
        starboard_extension, application=bot_application(starboards=boards, posts=posts)
    ) as (
        bot,
        env,
    ):
        allow_idle_reaction_workers(bot, env, monkeypatch)
        monkeypatch.setattr(bot, "refresh_posts", pending)
        channel = env.guild.create_text_channel("builds")
        builder = env.guild.add_member(env.create_user("builder"))
        voter = env.guild.add_member(env.create_user("voter"))
        message = await builder.send(channel, "A new design")
        record.result = StarboardVoteResult(((4, message.id),))
        withdraw.result = ((4, message.id),)

        await voter.react(message, "👍")
        record.assert_not_awaited()
        await voter.react(message, "⭐")
        (vote,) = record.records
        origin, emoji = vote.args
        actor = voters[0].require_user()
        assert (origin.id, origin.message.guild_id, origin.message.channel_id, origin.message.author_id) == (
            message.id,
            env.guild.id,
            channel.id,
            builder.id,
        )
        assert (actor.discord_user_id, actor.guild_id, emoji) == (voter.id, env.guild.id, "⭐")
        key = str(StarboardEntryKey(4, message.id))
        pending.assert_awaited_once_with("starboard_entry", key)

        await voter.unreact(message, "⭐")
        withdraw.assert_awaited_once_with(message.id, "⭐")
        withdrawn_by = voters[1].require_user()
        assert (withdrawn_by.discord_user_id, withdrawn_by.guild_id) == (voter.id, env.guild.id)
        assert pending.await_count == 2

        destination = bot.get_channel(env.guild.create_text_channel("starboard").id)
        assert isinstance(destination, discord.TextChannel)
        post = await destination.send("A new design")
        await posts.record(
            message_id=post.id,
            channel_id=destination.id,
            resource_kind="starboard_entry",
            resource_key=key,
            surface="starboard_entry",
            applied_revision=1,
        )
        monkeypatch.setattr(boards, "entry_state", AsyncCallRecorder(result=SimpleNamespace(origin=origin)))
        await voter.react(post, "⭐")
        assert record.records[-1].args == (origin, "⭐")
        await voter.unreact(post, "⭐")
        assert [call.args for call in withdraw.records[-2:]] == [(post.id, "⭐"), (message.id, "⭐")]
        assert pending.await_count == 4
