"""Settle polls that ended while some of their votes could not be counted."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, Self, cast, override

import discord
from whenever import Instant

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import ensure_account
from squid.bot.frame import ScreenFrame
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import tr, truncate_display_text
from squid.bot.voting.actors import resolve_actor
from squid.bot.voting.poll_composer import POLL_DURATION
from squid.bot.voting.poll_display import name_voters, poll_card, poll_tally, poll_weights
from squid.core.actors import UserActor
from squid.core.voting.application import VoteService
from squid.core.voting.application.services import FinalRecount
from squid.core.voting.domain import CastVoteResult, VoteSessionSnapshot
from squid_i18n import Text, md_tr
from squid_ui.ext.discord import Request, ResponseSpec, ScopeKind, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid
    from squid.bot.voting.cog import VoteCog

router = AppRoutes()

type _Node = ui.LayoutNode[ComponentsV2Target, Request]
type _Decide = Callable[[VoteService, ui.SubmitEvent[Request]], Awaitable[CastVoteResult]]

CARD_LIMIT = 10
"""How many unreadable cards a poll lists. A network poll can have one per server."""


@dataclass(frozen=True, slots=True)
class _Queue:
    """The polls waiting for a staff member, and what that member may do as of loading them."""

    actor: UserActor
    polls: tuple[VoteSessionSnapshot, ...]


class PollReviewScreen(Screen[None]):
    """The polls a staff member can settle, or the poll itself when only one is waiting."""

    policy = ResponseSpec(
        audience="personal", timeout=600, session=SessionSpec("poll-review", scope=ScopeKind.USER_GUILD)
    )

    settled: Text | None = ui.state(None)
    """The last decision and its poll, which has left the list and may have made way for another."""

    def __init__(
        self,
        client: RedstoneSquid,
        actor: Callable[[], Awaitable[UserActor]],
        *,
        recount: FinalRecount,
        poll_id: int | None = None,
    ) -> None:
        self._client = client
        self._resolve_actor = actor
        self._recount = recount
        self._poll_id = poll_id
        self.navigation = widgets.Navigation()
        self._browser = widgets.Browser[VoteSessionSnapshot, ComponentsV2Target, Request](
            lambda: self.queue.latest_value.polls,
            key="polls",
            identity=lambda poll: str(poll.id),
            label=lambda poll: truncate_display_text(_question(poll), 100),
            summary=_row,
            detail=self._detail,
            pagination=ui.pages.auto(size=10),
        )

    @router.route("/polls/review")
    @classmethod
    async def open(cls, request: AppRequest, poll_id: int | None = None) -> Self:
        """Open every poll the caller can settle in this server, or only `poll_id`."""
        bot, member = request.client, request.user
        if not isinstance(member, discord.Member):
            raise ScreenUnavailable(tr(t"poll-review-server-required = Use this in the poll's server."))
        if not (await resolve_actor(bot, member, account_id=None)).capabilities:
            raise ScreenUnavailable(tr(t"poll-review-denied = Only staff can review polls."))
        # Decisions are recorded under an account.
        account_id = await ensure_account(request)

        async def actor() -> UserActor:
            return await resolve_actor(bot, member.guild.get_member(member.id) or member, account_id=account_id)

        return cls(bot, actor, recount=cast("VoteCog", bot.get_cog("VoteCog")).reactions.count_cards, poll_id=poll_id)

    @ui.resource
    async def queue(self) -> _Queue:
        actor = await self._resolve_actor()
        assert actor.guild_id is not None
        pending = await self._client.application_for(actor).votes.pending_reviews(actor.guild_id)
        return _Queue(
            actor,
            tuple(
                poll
                for poll in pending
                if self._poll_id in (None, poll.id) and poll.can_review_poll(actor, recount_only=True)
            ),
        )

    @property
    def _shown(self) -> VoteSessionSnapshot | None:
        """The poll whose details and decisions are on screen."""
        if self.queue.latest_ready is None:
            return None
        polls = self.queue.latest_value.polls
        return polls[0] if len(polls) == 1 else self._browser.opened

    @override
    def render(self) -> ScreenFrame:
        ui.provide(widgets.navigation.current, self.navigation)
        shown = self._shown
        return ScreenFrame(
            title=tr(t"poll-review-title = Polls to review") if shown is None else tr(t"poll-review-one = Review poll"),
            body=(
                self.settled is not None and ui.status(self.settled),
                self.queue.render(self._body),
            ),
            actions=() if shown is None else self._decisions(shown),
        )

    def _body(self, queue: _Queue) -> _Node:
        polls = queue.polls
        if not polls:
            return ui.paragraph(tr(t"poll-review-empty = No polls are waiting for review."))
        return ui.stack(*self._detail(polls[0])) if len(polls) == 1 else self._browser

    def _detail(self, snapshot: VoteSessionSnapshot) -> tuple[_Node, ...]:
        poll = snapshot.poll
        assert poll is not None
        locations = {card.id: card for card in snapshot.messages}
        unreadable: list[ui.TextLike] = [
            locations[card].jump_url if card in locations else tr(t"poll-review-card-gone = A message that was deleted")
            for card in poll.unreadable_cards
        ]
        cards = unreadable[:CARD_LIMIT]
        if (more := len(unreadable) - CARD_LIMIT) > 0:
            cards.append(tr(t"poll-review-more-cards = and {more} more"))

        def card(voter_limit: int) -> _Node:
            return poll_card(
                poll.question,
                poll.description,
                None,
                None,
                ui.note(tr(t"poll-review-so-far = Counted so far")),
                *(
                    poll_tally(snapshot, voter_limit=voter_limit)
                    if snapshot.selections
                    else (ui.paragraph(tr(t"poll-review-no-votes = No votes.")),)
                ),
                poll_weights(poll.role_weights),
                whole=voter_limit > 0,
            )

        return (
            ui.paragraph(
                tr(
                    t"poll-review-why = I couldn't count every vote, because these poll messages were deleted or I can't read them:"
                )
                if cards
                else tr(t"poll-review-interrupted = Counting the votes was interrupted, so some may be missing.")
            ),
            *((ui.lines(*cards),) if cards else ()),
            name_voters(card),
        )

    def _decisions(
        self, snapshot: VoteSessionSnapshot
    ) -> tuple[ui.semantic.Action[Request] | ui.semantic.FormTrigger[Request], ...]:
        again = ui.action(
            tr(t"poll-review-retry = Count again"), partial(self._count_again, snapshot), key="retry", tone=ui.Tone.INFO
        )
        if not snapshot.can_review_poll(self.queue.latest_value.actor, recount_only=False):
            return (again,)

        question = truncate_display_text(_question(snapshot), 150)

        async def publish(votes: VoteService, event: ui.SubmitEvent[Request]) -> CastVoteResult:
            return await votes.finalize_poll(snapshot, reason=cast(str, event.values["reason"]))

        async def reopen(votes: VoteService, event: ui.SubmitEvent[Request]) -> CastVoteResult:
            deadline = Instant.now().add(seconds=cast(int, event.values["duration"]))
            return await votes.reopen_poll(snapshot, reason=cast(str, event.values["reason"]), deadline=deadline)

        async def void(votes: VoteService, event: ui.SubmitEvent[Request]) -> CastVoteResult:
            return await votes.void_poll(snapshot, reason=cast(str, event.values["reason"]))

        return (
            again,
            ui.form_trigger(
                tr(t"poll-review-publish = Publish result"),
                _decision_form(
                    tr(t"poll-review-publish-title = Publish the votes counted so far"),
                    tr(t"poll-review-publish-help = Missing votes stay out. This cannot be undone."),
                ),
                key="publish",
                on_submit=partial(
                    self._decide, publish, md_tr(t"poll-review-published = Published the result of **{question}**.")
                ),
            ),
            ui.form_trigger(
                tr(t"poll-review-reopen = Reopen voting"),
                _decision_form(
                    tr(t"poll-review-reopen-title = Reopen voting"),
                    tr(t"poll-review-reopen-help = Votes counted so far are kept."),
                    POLL_DURATION,
                ),
                key="reopen",
                on_submit=partial(
                    self._decide, reopen, md_tr(t"poll-review-reopened = Voting is open again on **{question}**.")
                ),
            ),
            ui.form_trigger(
                tr(t"poll-review-void = Cancel poll"),
                _decision_form(
                    tr(t"poll-review-void-title = Cancel this poll"),
                    tr(t"poll-review-void-help = It ends without a result. This cannot be undone."),
                ),
                key="void",
                on_submit=partial(
                    self._decide, void, md_tr(t"poll-review-voided = Cancelled **{question}**. It has no result.")
                ),
                tone=ui.Tone.DANGER,
            ),
        )

    async def _count_again(self, snapshot: VoteSessionSnapshot, event: ui.ActionEvent[Request]) -> None:
        result = await (await self._votes()).retry_poll_count(snapshot, recount=self._recount)
        if result.rejection is None and not result.just_closed:
            await event.notice(tr(t"poll-review-still-unreadable = I still couldn't count every vote."))
            await self.queue.reload()
            return
        question = truncate_display_text(_question(snapshot), 150)
        await self._show(
            event,
            result,
            md_tr(t"poll-review-counted = Counted every vote and published the result of **{question}**."),
        )

    async def _decide(self, decide: _Decide, done: Text, event: ui.SubmitEvent[Request]) -> None:
        await self._show(event, await decide(await self._votes(), event), done)

    async def _votes(self) -> VoteService:
        """Voting as the caller with their current roles."""
        return self._client.application_for(await self._resolve_actor()).votes

    async def _show(self, event: ui.interactions.ActionResponder, result: CastVoteResult, done: Text) -> None:
        if result.rejection is None:
            self.settled = done
            assert result.session is not None
            await self._client.refresh_posts("vote_session", str(result.session.id))
        else:
            await event.notice(
                tr(t"poll-review-changed = Someone else changed this poll, or you can no longer review it.")
            )
        await self.queue.reload()


def _question(snapshot: VoteSessionSnapshot) -> str:
    assert snapshot.poll is not None
    return " ".join(snapshot.poll.question.split())


def _row(snapshot: VoteSessionSnapshot) -> ui.TextLike:
    poll, question = snapshot.poll, truncate_display_text(_question(snapshot), 150)
    assert poll is not None
    row = ui.md(t"**{question}**")
    if poll.voting_ended_at is None:
        return row
    ended = ui.timestamp(poll.voting_ended_at.to_stdlib(), style=ui.semantic.TimeStyle.RELATIVE)
    return Text.join(" · ", (row, tr(t"poll-review-ended = ended {ended}")))


def _decision_form(
    title: Text, consequence: Text, *fields: ui.forms.FormField[Any, Any]
) -> ui.forms.FormSpec[Request[Any, Any]]:
    """Ask for the reason kept in the poll's history, after any `fields` the decision needs."""
    reason = ui.forms.TextField(
        key="reason", label=tr(t"poll-review-reason = Reason"), description=consequence, maximum=500
    )
    return ui.forms.FormSpec[Request[Any, Any]](title, (*fields, reason))
