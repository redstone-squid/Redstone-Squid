"""Find a server's open and recently ended polls."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Self, override

import discord

import squid_ui as ui
from squid.bot.frame import ScreenFrame
from squid.bot.routes import AppRequest, ScreenUnavailable
from squid.bot.ui import tr, truncate_display_text
from squid.bot.utils.permissions import member_can_view
from squid.bot.voting.actors import resolve_actor
from squid.core.voting.domain import VoteSessionSnapshot
from squid.core.voting.schedules import ScheduledPoll
from squid_i18n import Text, mention
from squid_ui.ext.discord import Request, ResponseSpec, ScopeKind, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target


@dataclass(frozen=True, slots=True)
class ListedPoll:
    """A poll, the card the reader can open, and whether they voted in it."""

    snapshot: VoteSessionSnapshot
    url: str
    voted: bool

    def row(self) -> ui.LayoutNode[ComponentsV2Target, Request]:
        poll = self.snapshot.poll
        assert poll is not None
        question = truncate_display_text(" ".join(poll.question.split()), 150)
        when = ui.timestamp(
            (poll.deadline if self.snapshot.is_open else poll.voting_ended_at or poll.deadline).to_stdlib(),
            style=ui.semantic.TimeStyle.RELATIVE,
        )
        about = [
            tr(t"poll-list-closes = Closes {when}") if self.snapshot.is_open else tr(t"poll-list-ended = Closed {when}")
        ]
        if self.voted:
            about.append(tr(t"poll-list-voted = ✅ Voted"))
        return ui.paragraph(ui.md(t"**{ui.text_link(question, self.url)}**\n{Text.join(' · ', about)}"))


class PollListScreen(Screen[None]):
    """The polls a member can open in this server, linked to their cards."""

    polls: Sequence[ListedPoll]
    scheduled: Sequence[ScheduledPoll] = ()

    policy = ResponseSpec(
        audience="personal", timeout=600, session=SessionSpec("poll-list", scope=ScopeKind.USER_GUILD)
    )

    @classmethod
    async def open(cls, request: AppRequest) -> Self:
        """List the polls whose card the caller can see in this server."""
        bot, member = request.client, request.user
        if not isinstance(member, discord.Member):
            raise ScreenUnavailable(tr(t"poll-list-server-required = Use this command in a server."))
        account_id = await bot.account_ids.resolve(lambda: bot.current_application().accounts, member.id)
        actor = await resolve_actor(bot, member, account_id=account_id)
        guild = member.guild
        visible: dict[int, bool] = {}
        polls: list[ListedPoll] = []
        for snapshot in await bot.application_for(actor).votes.guild_polls(guild.id):
            for card in snapshot.messages:
                if card.guild_id != guild.id:
                    continue
                if card.channel_id not in visible:
                    visible[card.channel_id] = await member_can_view(
                        guild.get_channel_or_thread(card.channel_id), member.id
                    )
                if visible[card.channel_id]:
                    polls.append(ListedPoll(snapshot, card.jump_url, voted=bool(snapshot.ballot_of(actor))))
                    break
        schedules = []
        for draft in await bot.application_for(actor).votes.scheduled_polls():
            if draft.channel_id not in visible:
                visible[draft.channel_id] = await member_can_view(
                    guild.get_channel_or_thread(draft.channel_id), member.id
                )
            if visible[draft.channel_id]:
                schedules.append(draft)
        return cls(polls, schedules)

    @override
    def render(self) -> ScreenFrame:
        title = tr(t"poll-list-title = Polls")
        if not self.polls and not self.scheduled:
            command = self.mention("poll")
            return ScreenFrame(
                title=title,
                body=ui.paragraph(tr(t"poll-list-empty = No open or recent polls. Create one with {command}.")),
            )
        rows: list[ui.LayoutNode[ComponentsV2Target, Request]] = []
        if self.scheduled:
            rows.append(ui.heading(tr(t"poll-upcoming = Scheduled"), level=3).keep_with_next())
            rows.append(
                ui.note(
                    tr(
                        t"poll-upcoming-hint = Use /poll edit in the original channel to change yours, or /polls cancel with the ID."
                    )
                )
            )
            for draft in self.scheduled:
                question = truncate_display_text(" ".join(draft.settings.question.split()), 120)
                channel = mention(draft.channel_id, kind="channel")
                when = ui.timestamp(draft.starts.to_stdlib())
                state = tr(t"poll-failed = Failed to open") if draft.failed else tr(t"poll-opens = Opens {when}")
                rows.append(ui.paragraph(ui.md(t"**#{draft.id} · {question}**\n{channel} · {state}")))
        for heading, is_open in (
            (tr(t"poll-list-open = Open"), True),
            (tr(t"poll-list-recent = Recently closed"), False),
        ):
            if group := [poll.row() for poll in self.polls if poll.snapshot.is_open is is_open]:
                rows += [ui.heading(heading, level=3).keep_with_next(), *group]
        return ScreenFrame(title=title, body=ui.paginated(*rows, page_size=12))
