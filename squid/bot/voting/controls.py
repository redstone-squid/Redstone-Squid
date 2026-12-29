"""The controls that end vote cards: a button per choice on anonymous polls, then My vote, Close poll and so on.

The message containing the clicked control identifies the session. All read an
existing account without creating one. The shared card labels are fixed; personal
replies use the caller's locale.
"""

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, cast

import discord

import squid_ui as ui
from squid.bot.cases_cog import discuss_submission
from squid.bot.routes import AppRequest, AppRoutes
from squid.bot.submission.ui.impact import RecordImpact
from squid.bot.ui import text_node, truncate_display_text
from squid.bot.voting.actors import describe_rejection, find_ballot, resolve_actor
from squid.bot.voting.poll_display import poll_options
from squid.bot.voting.poll_review import PollReviewScreen
from squid.core.actors import Actor, UserActor
from squid.core.i18n import tr
from squid.core.voting.domain import (
    BuildEditVoteTarget,
    BuildVoteTarget,
    VoteChoice,
    VoteRejection,
    VoteSelection,
    VoteSessionSnapshot,
    VoteStatus,
)
from squid_i18n import Text
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.target_types import ComponentsV2Target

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

CHOICE_LABEL_LIMIT = 80
"""Characters Discord allows on a button. The card lists each choice in full."""


def vote_controls(snapshot: VoteSessionSnapshot, poll_url: str | None = None) -> tuple[ui.semantic.Actions, ...]:
    """The control rows a vote card ends with, or nothing when it has none.

    Anonymous cards never show who voted, so My vote is where a voter can see or
    withdraw their ballot. In a multiple-choice poll it is also where they vote.
    Visible polls keep reactions and skip it.
    """
    controls: list[ui.semantic.Action | ui.semantic.Link] = []
    if snapshot.is_open and snapshot.is_anonymous:
        controls.append(
            ui.action(tr(t"vote-controls-vote = Vote"), my_vote.bind(), key="mine", tone=ui.Tone.INFO)
            if snapshot.multiple_choice
            else ui.action(tr(t"vote-controls-mine = My vote"), my_vote.bind(), key="mine")
        )
    target = snapshot.target
    if snapshot.is_open and isinstance(target, BuildVoteTarget | BuildEditVoteTarget) and target.submission_id:
        controls.append(RecordImpact.review_action(target.build_id, submission=target.submission_id, vote=snapshot.id))
        # Everyone sees the card, so Discuss tells anyone but staff where they can write instead.
        controls.append(
            ui.action(
                tr(t"vote-controls-discuss = Discuss"),
                discuss_submission.bind(submission_id=target.submission_id),
                key="discuss",
            )
        )
    if snapshot.is_open and snapshot.poll is not None:
        controls.append(
            ui.action(
                tr(t"bot-voting-controls-close-poll = Close poll"),
                close_poll.bind(),
                key="close",
            )
        )
    if poll_url is not None:
        controls.append(ui.link(tr(t"vote-controls-website = Open on website"), poll_url, key="website"))
    if snapshot.status is VoteStatus.REVIEW:
        controls.append(
            ui.action(
                tr(t"vote-controls-review-poll = Review poll"),
                PollReviewScreen.open.bind(poll_id=snapshot.id),
                key="review",
            )
        )
    rows = (ui.actions(*controls, key="vote.controls", overflow="menu"),) if controls else ()
    if snapshot.is_open and not snapshot.uses_reactions and not snapshot.multiple_choice:
        choices = (
            ui.action(
                ui.plain(truncate_display_text(label, CHOICE_LABEL_LIMIT)),
                choose_option.bind(number=number),
                key=f"choice.{option_id}",
                emoji=emoji,
            )
            for number, (option_id, label, emoji) in enumerate(poll_options(snapshot), 1)
        )
        return (ui.actions(*choices, key="vote.choices", overflow="wrap"), *rows)
    return rows


def option_name(snapshot: VoteSessionSnapshot, option_id: str) -> ui.TextLike:
    """How cards name an option: its label, or what choosing it does on a threshold vote."""
    option = snapshot.menu.option(option_id)
    if option is None:
        return option_id
    return option.label or CHOICE_VERBS.get(snapshot.kind, {}).get(option.choice, option.id)


@votes.route("/choices/{number}/cast")
async def choose_option(request: AppRequest, number: int) -> None:
    """Vote for the clicked poll's choice at this place in its list, and privately confirm it."""
    snapshot = await _clicked_session(request)
    if snapshot is None:
        return
    choices = poll_options(snapshot) if snapshot.poll is not None else []
    if number > len(choices):
        await _refuse(request, VoteRejection.INVALID_OPTION)
        return
    # Pressing the same choice twice keeps the vote; Withdraw vote is the way to take it back.
    voted = await _choose(request, snapshot, (choices[number - 1][0],))
    if voted is not None:
        await request.respond(_ballot_view(*voted), audience="personal")


@votes.route("/{vote_session_id}/choices")
async def choose_options(request: AppRequest, vote_session_id: int) -> None:
    """Replace the caller's ballot in a multiple-choice poll with what they left selected in its menu."""
    interaction = request.interaction
    assert interaction is not None
    snapshot = await request.client.current_application().votes.get_session(vote_session_id)
    if snapshot is None:
        await _refuse(request, VoteRejection.NOT_FOUND)
        return
    voted = await _choose(request, snapshot, cast("dict[str, Any]", interaction.data or {}).get("values", ()))
    if voted is not None:
        await request.replace(_ballot_view(*voted))


async def _choose(
    request: AppRequest, snapshot: VoteSessionSnapshot, option_ids: Sequence[str]
) -> tuple[VoteSessionSnapshot, tuple[VoteSelection, ...]] | None:
    """Store the caller's choices and return the ballot they now have, or None once they are refused."""
    actor = await _voter(request)
    if actor is None:
        return None
    result = await request.client.application_for(actor).votes.choose(snapshot.id, option_ids)
    if result.rejection is not None or result.session is None:
        await _refuse(request, result.rejection or VoteRejection.NOT_FOUND)
        return None
    await request.client.refresh_posts("vote_session", str(snapshot.id))
    return result.session, find_ballot(result.session, actor)[1]


@votes.route("/mine")
async def my_vote(request: AppRequest) -> None:
    """Privately show the caller's ballot on the clicked card, with ways to change or withdraw it."""
    snapshot = await _clicked_session(request)
    if snapshot is None:
        return
    actor = await _voter(request)
    if actor is None:
        return
    if not snapshot.is_open:
        await _refuse(request, VoteRejection.CLOSED)
        return
    await request.respond(_ballot_view(snapshot, find_ballot(snapshot, actor)[1]), audience="personal")


def _ballot_view(
    snapshot: VoteSessionSnapshot, ballot: tuple[VoteSelection, ...]
) -> ui.LayoutNode[ComponentsV2Target, Request]:
    """What the caller voted and how to change it. A multiple-choice poll is voted on right here."""
    picking = snapshot.multiple_choice and not snapshot.uses_reactions
    if not ballot and not picking:
        return text_node(tr(t"vote-mine-none = You haven't voted."))
    emojis = {option_id: emoji for option_id, _, emoji in poll_options(snapshot)} if snapshot.poll is not None else {}
    names: list[Text] = []
    for selection in ballot:
        name = option_name(snapshot, selection.option_id)
        emoji = selection.emoji or emojis.get(selection.option_id)
        names.append(ui.md(t"{ui.emoji_text(emoji)} **{name}**") if emoji else ui.md(t"**{name}**"))
    choices = Text.join(", ", names)
    if picking:
        change = ui.choices(
            *(
                ui.choice(ui.plain(truncate_display_text(label, CHOICE_LABEL_LIMIT)), key=option_id, emoji=emoji)
                for option_id, label, emoji in poll_options(snapshot)
            ),
            key="choices",
            selection=tuple(selection.option_id for selection in ballot),
            on_change=choose_options.bind(vote_session_id=snapshot.id),
            minimum=0,
            maximum=len(snapshot.menu.options),
            placeholder=tr(t"vote-mine-pick = Pick as many as you want"),
        )
    elif snapshot.uses_reactions:
        change = ui.note(tr(t"vote-mine-change = React with another option to change your vote."))
    else:
        change = ui.note(tr(t"vote-mine-change-button = Press another choice to change your vote."))
    withdraw = ui.action(
        tr(t"vote-mine-withdraw = Withdraw vote"),
        withdraw_vote.bind(vote_session_id=snapshot.id),
        key="withdraw",
        tone=ui.Tone.DANGER,
    )
    return ui.stack(
        ui.paragraph(
            tr(t"vote-mine-choices = You voted {choices}.") if ballot else tr(t"vote-mine-none = You haven't voted.")
        ),
        change,
        *((ui.actions(withdraw, key="actions", overflow="menu"),) if ballot else ()),
    )


@votes.route("/{vote_session_id}/withdraw")
async def withdraw_vote(request: AppRequest, vote_session_id: int) -> None:
    """Remove the caller's ballot from an open session and update its cards."""
    bot = request.client
    snapshot = await bot.current_application().votes.get_session(vote_session_id)
    if snapshot is None:
        await _refuse(request, VoteRejection.NOT_FOUND)
        return
    voter = await _voter(request)
    if voter is None:
        return
    actor, ballot = find_ballot(snapshot, voter)
    if not ballot:
        await request.replace(text_node(tr(t"vote-mine-withdrawn = Your vote was withdrawn.")))
        return
    result = await bot.application_for(actor).votes.clear_vote(snapshot.id)
    if result.rejection is not None:
        await _refuse(request, result.rejection)
        return
    await bot.refresh_posts("vote_session", str(snapshot.id))
    await request.replace(text_node(tr(t"vote-mine-withdrawn = Your vote was withdrawn.")))


@polls.route("/close")
async def close_poll(request: AppRequest) -> None:
    """Ask the poll's author or staff to confirm closing the clicked poll early."""
    snapshot = await _clicked_session(request)
    if snapshot is None or await _closing_actor(request, snapshot) is None:
        return
    assert snapshot.poll is not None
    confirm = ui.action(
        tr(t"bot-voting-controls-close-poll = Close poll"),
        confirm_close_poll.bind(vote_session_id=snapshot.id),
        key="confirm",
        tone=ui.Tone.DANGER,
    )
    await request.respond(
        ui.section(
            ui.paragraph(ui.plain(snapshot.poll.question)),
            ui.note(tr(t"poll-close-consequence = This cannot be undone.")),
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
    # Count reactions added while the bot was offline before the result is fixed.
    vote_cog = cast("VoteCog | None", bot.get_cog("VoteCog"))
    result = await bot.application_for(actor).votes.close(
        snapshot.id, recount=vote_cog.reactions.count_cards if vote_cog else None
    )
    if result.rejection is not None or result.session is None:
        await _refuse(request, result.rejection or VoteRejection.NOT_FOUND)
        return
    await bot.refresh_posts("vote_session", str(result.session.id))
    if not result.just_closed:
        await request.replace(
            text_node(
                tr(
                    t"poll-final-count-pending = Voting has ended. The result will appear on the poll once the last votes are counted."
                )
            )
        )
        return
    # The poll shows its result, so only a caller without a prompt to close needs telling.
    if not await request.dismiss():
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
    await request.replace(text_node(describe_rejection(rejection)))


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


async def _voter(request: AppRequest) -> UserActor | None:
    """The caller as a voter, or None once a caller outside a guild is refused."""
    member = request.user
    if not isinstance(member, discord.Member):
        await _refuse(request, VoteRejection.WRONG_GUILD)
        return None
    bot = request.client
    account_id = await bot.account_ids.resolve(lambda: bot.current_application().accounts, member.id)
    return await resolve_actor(bot, member, account_id=account_id)
