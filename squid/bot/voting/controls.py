"""The controls that end vote cards: My vote on anonymous cards and Close poll on polls.

The message containing the clicked control identifies the session. Both read an
existing account without creating one. The shared card labels are fixed; personal
replies use the caller's locale.
"""

from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

import discord

import squid_ui as ui
from squid.bot.cases_cog import discuss_submission
from squid.bot.routes import AppRequest, AppRoutes
from squid.bot.submission.ui.impact import RecordImpact
from squid.bot.ui import text_node
from squid.bot.voting.actors import describe_rejection, resolve_actor
from squid.core.actors import Actor, UserActor
from squid.core.i18n import tr
from squid.core.voting.domain import (
    BuildEditVoteTarget,
    BuildVoteTarget,
    VoteChoice,
    Voter,
    VoteRejection,
    VoteSelection,
    VoteSessionSnapshot,
)
from squid_i18n import md_tr
from squid_ui.ext.discord import Request

router = AppRoutes()


if TYPE_CHECKING:
    from squid.bot.voting.cog import VoteCog


polls = router.group("/polls")
votes = router.group("/votes")

CHOICE_VERBS = {
    "build": {
        VoteChoice.APPROVE: tr(t"vote-card-choice-accept = accept"),
        VoteChoice.DENY: tr(t"vote-card-choice-deny = deny"),
    },
    "build_edit": {
        VoteChoice.APPROVE: tr(t"vote-card-choice-accept = accept"),
        VoteChoice.DENY: tr(t"vote-card-choice-deny = deny"),
    },
    "delete_log": {
        VoteChoice.APPROVE: tr(t"vote-card-choice-delete = delete"),
        VoteChoice.DENY: tr(t"vote-card-choice-keep = keep"),
    },
}
"""What approving and denying mean on each kind of threshold vote, as cards word them."""


def vote_controls(snapshot: VoteSessionSnapshot) -> tuple[ui.semantic.Actions, ...]:
    """The control row an open vote card ends with, or nothing when it has none.

    Anonymous cards remove each reaction once counted, so My vote is the only place a
    voter can see or withdraw their ballot. Visible polls keep reactions and skip it.
    """
    controls = []
    if snapshot.is_open and snapshot.is_anonymous:
        controls.append(ui.routed_action(tr(t"vote-controls-mine = My vote"), my_vote.custom_id(), key="mine"))
    target = snapshot.target
    if snapshot.is_open and isinstance(target, BuildVoteTarget | BuildEditVoteTarget) and target.submission_id:
        controls.append(RecordImpact.review_action(target.build_id, submission=target.submission_id, vote=snapshot.id))
        # Everyone sees the card, so Discuss tells anyone but staff where they can write instead.
        controls.append(
            ui.routed_action(
                tr(t"vote-controls-discuss = Discuss"),
                discuss_submission.custom_id(submission_id=target.submission_id),
                key="discuss",
            )
        )
    if snapshot.is_open and snapshot.poll is not None:
        controls.append(
            ui.routed_action(
                tr(t"bot-voting-controls-close-poll = Close poll"),
                close_poll.custom_id(),
                key="close",
            )
        )
    return (ui.actions(*controls, key="vote.controls", overflow="menu"),) if controls else ()


def option_name(snapshot: VoteSessionSnapshot, option_id: str) -> ui.TextLike:
    """How cards name an option: its label, or what choosing it does on a threshold vote."""
    option = snapshot.menu.option(option_id)
    if option is None:
        return option_id
    return option.label or CHOICE_VERBS.get(snapshot.kind, {}).get(option.choice, option.id)


@votes.route("/mine")
async def my_vote(request: AppRequest) -> None:
    """Privately show the caller's ballot on the clicked card, with a way to withdraw it."""
    snapshot = await _clicked_session(request)
    if snapshot is None:
        return
    ballot = await _ballot(request, snapshot)
    if ballot is None:
        return
    _, selection = ballot
    if selection is None:
        await request.respond(
            text_node(tr(t"vote-mine-none = You have not voted on this. React to the card to vote.")),
            audience="personal",
        )
        return
    emoji = ui.emoji_text(selection.emoji) if selection.emoji else ""
    choice = option_name(snapshot, selection.option_id)
    withdraw = ui.routed_action(
        tr(t"vote-mine-withdraw = Withdraw vote"),
        withdraw_vote.custom_id(vote_session_id=snapshot.id),
        key="withdraw",
        tone=ui.Tone.DANGER,
    )
    await request.respond(
        ui.stack(
            ui.paragraph(md_tr(t"vote-mine-cast = You voted {emoji} **{choice}**.")),
            ui.note(tr(t"vote-mine-change = React with another option to change your vote.")),
            ui.actions(withdraw, key="actions", overflow="menu"),
        ),
        audience="personal",
    )


@votes.route("/{vote_session_id}/withdraw")
async def withdraw_vote(request: AppRequest, vote_session_id: int) -> None:
    """Remove the caller's ballot from an open session and update its cards."""
    bot = request.client
    snapshot = await bot.current_application().votes.get_session(vote_session_id)
    if snapshot is None:
        await _refuse(request, VoteRejection.NOT_FOUND)
        return
    ballot = await _ballot(request, snapshot)
    if ballot is None:
        return
    actor, selection = ballot
    if selection is None:
        await request.respond(text_node(tr(t"vote-mine-withdrawn = Your vote was withdrawn.")), audience="personal")
        return
    result = await bot.application_for(actor).votes.clear_vote(snapshot.id)
    if result.rejection is not None:
        await _refuse(request, result.rejection)
        return
    await bot.refresh_posts("vote_session", str(snapshot.id))
    await request.respond(text_node(tr(t"vote-mine-withdrawn = Your vote was withdrawn.")), audience="personal")


@polls.route("/close")
async def close_poll(request: AppRequest) -> None:
    """Ask the poll's author or staff to confirm closing the clicked poll early."""
    snapshot = await _clicked_session(request)
    if snapshot is None or await _closing_actor(request, snapshot) is None:
        return
    assert snapshot.poll is not None
    confirm = ui.routed_action(
        tr(t"bot-voting-controls-close-poll = Close poll"),
        confirm_close_poll.custom_id(vote_session_id=snapshot.id),
        key="confirm",
        tone=ui.Tone.DANGER,
    )
    await request.respond(
        ui.section(
            ui.paragraph(ui.plain(snapshot.poll.question)),
            ui.note(tr(t"poll-close-consequence = Voting ends now and the result is final. This cannot be undone.")),
            ui.actions(confirm, key="actions", overflow="menu"),
            title=tr(t"poll-close-question = Close this poll early?"),
        ),
        audience="personal",
    )


@polls.route("/{vote_session_id}/close")
async def confirm_close_poll(request: AppRequest, vote_session_id: int) -> None:
    """End a poll early, recounting its cards first and then tallying it where it stands."""
    bot = request.client
    snapshot = await bot.current_application().votes.get_session(vote_session_id)
    if snapshot is None:
        await _refuse(request, VoteRejection.NOT_FOUND)
        return
    actor = await _closing_actor(request, snapshot)
    if actor is None:
        return
    # Count reactions added while the bot was offline before the result is fixed. Reading
    # every voter can outlast Discord's three-second reply window, hence the deferral.
    vote_cog = cast("VoteCog | None", bot.get_cog("VoteCog"))
    await request.defer()
    result = await bot.application_for(actor).votes.close(
        snapshot.id, recount=vote_cog.reactions.count_cards if vote_cog else None
    )
    if result.rejection is not None or result.session is None:
        await _refuse(request, result.rejection or VoteRejection.NOT_FOUND)
        return
    await bot.refresh_posts("vote_session", str(result.session.id))
    if not result.just_closed:
        await request.respond(
            text_node(
                tr(
                    t"poll-final-count-pending = Voting has ended. The result will appear on the poll once the last votes are counted."
                )
            ),
            audience="personal",
        )
        return
    await request.respond(text_node(tr(t"bot-voting-controls-poll-closed = Poll closed.")), audience="personal")


async def _closing_actor(request: AppRequest, snapshot: VoteSessionSnapshot) -> Actor | None:
    """The caller if they may close this poll, or `None` once they have been refused."""
    bot = request.client
    member = request.user
    if not isinstance(member, discord.Member):
        await _refuse(request, VoteRejection.WRONG_GUILD)
        return None
    account_id = await bot.account_ids.resolve(lambda: bot.current_application().accounts, member.id)
    actor = await resolve_actor(bot, member, account_id=account_id or 0)
    rejection = snapshot.can_close(actor)
    if rejection is not None:
        await _refuse(request, rejection)
        return None
    return actor


async def _refuse(request: Request[Any, Any], rejection: VoteRejection) -> None:
    await request.respond(
        text_node(describe_rejection(rejection)),
        audience="personal",
    )


async def _clicked_session(request: AppRequest) -> VoteSessionSnapshot | None:
    """The session whose card holds the clicked control, or None once the click is refused."""
    interaction = request.interaction
    assert interaction is not None
    message = interaction.message
    snapshot = (
        None
        if message is None
        else await request.client.current_application().votes.get_session_for_message(message.id)
    )
    if snapshot is None:
        await _refuse(request, VoteRejection.NOT_FOUND)
    return snapshot


async def _ballot(request: AppRequest, snapshot: VoteSessionSnapshot) -> tuple[UserActor, VoteSelection | None] | None:
    """The caller as a voter and their ballot, or None once a caller outside a guild is refused."""
    member = request.user
    if not isinstance(member, discord.Member):
        await _refuse(request, VoteRejection.WRONG_GUILD)
        return None
    bot = request.client
    account_id = await bot.account_ids.resolve(lambda: bot.current_application().accounts, member.id)
    actor = await resolve_actor(bot, member, account_id=account_id)
    selection = snapshot.selection_for(Voter.of(actor))
    if selection is None and account_id is not None:
        # A ballot cast before the account existed stays under the Discord ID until the
        # account votes in the session, so that voter is the one to withdraw.
        discord_actor = replace(actor, account_id=None)
        selection = snapshot.selection_for(Voter.of(discord_actor))
        if selection is not None:
            actor = discord_actor
    return actor, selection
