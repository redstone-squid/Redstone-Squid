"""The controls that end vote cards: a button per choice on anonymous votes, then My vote, Discuss and so on.

The message containing the clicked control identifies the session. All read an
existing account without creating one. The shared card labels are fixed; personal
replies use the caller's locale.
"""

from collections.abc import Callable, Sequence
from typing import Any, cast

import discord

import squid_ui as ui
from squid.bot.cases_cog import discuss_submission
from squid.bot.routes import AppRequest, AppRoutes
from squid.bot.submission.ui.impact import RecordImpact
from squid.bot.ui import text_node, truncate_display_text
from squid.bot.voting.actors import describe_rejection, resolve_actor
from squid.bot.voting.poll_display import poll_options
from squid.bot.voting.poll_review import PollReviewScreen
from squid.bot.voting.poll_voters import SEE_VOTERS, PollVotersScreen
from squid.core.actors import UserActor
from squid.core.conversations.reasons import VOTER_REASONS
from squid.core.i18n import tr
from squid.core.voting.domain import (
    BuildEditVoteTarget,
    BuildVoteTarget,
    VoteChoice,
    VoteOption,
    VoteRejection,
    VoteSelection,
    VoteSessionSnapshot,
    VoteStatus,
)
from squid_i18n import Text
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()

votes = router.group("/votes")

REVIEW_CHOICES = {
    VoteChoice.APPROVE: (tr(t"vote-controls-accept = Accept"), ui.Tone.SUCCESS),
    VoteChoice.DENY: (tr(t"vote-controls-deny = Deny"), ui.Tone.DANGER),
}
"""How build reviews word and colour their unlabelled options."""

CHOICE_LABEL_LIMIT = 80
"""Characters Discord allows on a button. The card lists each choice in full."""


def button_options(snapshot: VoteSessionSnapshot, guild_id: int | None) -> list[tuple[VoteOption, str]]:
    """The options a card in this guild has buttons for, each with the first emoji that selects it there.

    A poll shows its own guild's emojis on every card.
    """
    if snapshot.poll is not None:
        guild_id = snapshot.poll.guild_id
    emojis: dict[str, str] = {}
    for alias in snapshot.menu.aliases_for_guild(guild_id or 0):
        emojis.setdefault(alias.option_id, alias.emoji)
    return [(option, emojis[option.id]) for option in snapshot.menu.options if option.id in emojis]


def vote_controls(
    snapshot: VoteSessionSnapshot,
    guild_id: int | None = None,
    poll_url: str | None = None,
    *,
    see_voters: bool = False,
    emoji_is_usable: Callable[[str], bool] = lambda _emoji: True,
) -> tuple[ui.semantic.Actions, ...]:
    """The control rows a vote card in this guild ends with, or nothing when it has none.

    Anonymous cards never show who voted, so My vote is where a voter can see or
    withdraw their ballot. In a multiple-choice poll it is also where they vote.
    Visible polls keep reactions and skip it. *see_voters* adds a button that lists every voter,
    for a card that cannot name them all. Discord refuses a whole card over one deleted emoji, so
    buttons leave out any that fails *emoji_is_usable*.
    """
    target = snapshot.target
    submission_id = target.submission_id if isinstance(target, BuildVoteTarget | BuildEditVoteTarget) else None
    controls = (
        snapshot.is_open
        and snapshot.is_anonymous
        and (
            ui.action(tr(t"vote-controls-vote = Vote"), my_vote.bind(), tone=ui.Tone.INFO)
            if snapshot.multiple_choice
            else ui.action(tr(t"vote-controls-mine = My vote"), my_vote.bind())
        ),
        see_voters and ui.action(SEE_VOTERS, PollVotersScreen.open.bind(poll_id=snapshot.id)),
        snapshot.is_open
        and isinstance(target, BuildVoteTarget | BuildEditVoteTarget)
        and RecordImpact.vote_action(snapshot.id),
        # Everyone sees the card, so Discuss tells anyone but staff where they can write instead.
        snapshot.is_open
        and submission_id is not None
        and ui.action(
            tr(t"vote-controls-discuss = Discuss"),
            discuss_submission.bind(submission_id=submission_id),
        ),
        poll_url is not None and ui.link(tr(t"vote-controls-website = Open on website"), poll_url),
        snapshot.status is VoteStatus.REVIEW
        and ui.action(
            tr(t"vote-controls-review-poll = Review poll"),
            PollReviewScreen.open.bind(poll_id=snapshot.id),
        ),
    )
    rows = (ui.actions(*controls, overflow="menu"),) if any(controls) else ()
    if snapshot.is_open and not snapshot.uses_reactions and not snapshot.multiple_choice:
        choices = (
            ui.action(
                ui.plain(truncate_display_text(option.label, CHOICE_LABEL_LIMIT))
                if option.label
                else option_name(snapshot, option.id),
                choose_option.bind(number=number),
                emoji=emoji if emoji_is_usable(emoji) else None,
                tone=REVIEW_CHOICES[option.choice][1] if option.choice in REVIEW_CHOICES else ui.Tone.NEUTRAL,
            )
            for number, (option, emoji) in enumerate(button_options(snapshot, guild_id), 1)
        )
        return (ui.actions(*choices, overflow="wrap"), *rows)
    return rows


def option_name(snapshot: VoteSessionSnapshot, option_id: str) -> ui.TextLike:
    """How cards name an option: its label, or what choosing it does on a build review."""
    option = snapshot.menu.option(option_id)
    if option is None:
        return option_id
    if option.label or option.choice not in REVIEW_CHOICES:
        return option.label or option.id
    return REVIEW_CHOICES[option.choice][0]


@votes.route("/choices/{number}/cast")
async def choose_option(request: AppRequest, number: int) -> None:
    """Vote for the clicked card's option at this place among its buttons, and privately confirm it."""
    snapshot = await _clicked_session(request)
    if snapshot is None:
        return
    guild = request.guild
    options = button_options(snapshot, None if guild is None else guild.id)
    if number > len(options):
        await _refuse(request, VoteRejection.INVALID_OPTION)
        return
    # Pressing the same choice twice keeps the vote; Withdraw vote is the way to take it back.
    voted = await _choose(request, snapshot, (options[number - 1][0].id,))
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
    return result.session, result.session.ballot_of(actor)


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
    await request.respond(_ballot_view(snapshot, snapshot.ballot_of(actor)), audience="personal")


def _ballot_view(
    snapshot: VoteSessionSnapshot, ballot: tuple[VoteSelection, ...]
) -> ui.LayoutNode[ComponentsV2Target, Request]:
    """What the caller voted and how to change it. A multiple-choice poll is voted on right here."""
    picking = snapshot.multiple_choice
    if not ballot and not picking:
        return text_node(tr(t"vote-mine-none = You haven't voted."))
    emojis = {option_id: emoji for option_id, _, emoji in poll_options(snapshot)} if snapshot.poll is not None else {}
    names: list[Text] = []
    for selection in ballot:
        name = option_name(snapshot, selection.option_id)
        emoji = selection.emoji or emojis.get(selection.option_id)
        names.append(ui.md(t"{ui.emoji_text(emoji)} **{name}**") if emoji else ui.md(t"**{name}**"))
    choices = Text.join(", ", names)
    if not ballot:
        summary = tr(t"vote-mine-none = You haven't voted.")
    elif len(ballot) == 1:
        summary = tr(t"vote-mine-single = Your vote · {choices}")
    else:
        summary = tr(t"vote-mine-choices = Your votes · {choices}")
    if not snapshot.is_open:
        # This vote reached a threshold and closed the review, so it can no longer be changed.
        return text_node(summary)
    if picking:
        change = ui.choices(
            *(
                ui.choice(ui.plain(truncate_display_text(label, CHOICE_LABEL_LIMIT)), key=option_id, emoji=emoji)
                for option_id, label, emoji in poll_options(snapshot)
            ),
            selection=tuple(selection.option_id for selection in ballot),
            on_change=choose_options.bind(vote_session_id=snapshot.id),
            minimum=0,
            maximum=len(snapshot.menu.options),
            placeholder=tr(t"vote-mine-pick = Select one or more choices"),
        )
    else:
        change = ui.note(tr(t"vote-mine-change-button = Select a different choice to change your vote."))
    withdraw = ui.action(
        tr(t"vote-mine-withdraw = Withdraw vote"),
        withdraw_vote.bind(vote_session_id=snapshot.id),
        tone=ui.Tone.DANGER,
    )
    return ui.stack(
        ui.paragraph(summary),
        change,
        _denied(snapshot, ballot)
        and ui.choices(
            *(ui.choice(reason.title, key=reason.code) for reason in VOTER_REASONS),
            selection=ballot[0].reasons,
            on_change=give_reasons.bind(vote_session_id=snapshot.id),
            minimum=0,
            maximum=len(VOTER_REASONS),
            placeholder=tr(t"vote-mine-reasons = Say why (optional, anonymous)"),
        ),
        bool(ballot) and ui.actions(withdraw, overflow="menu"),
    )


def _denied(snapshot: VoteSessionSnapshot, ballot: tuple[VoteSelection, ...]) -> bool:
    """Whether the ballot is against a build review, which voters may explain."""
    option = snapshot.menu.option(ballot[0].option_id) if snapshot.poll is None and ballot else None
    return option is not None and option.choice is VoteChoice.DENY


@votes.route("/{vote_session_id}/reasons")
async def give_reasons(request: AppRequest, vote_session_id: int) -> None:
    """Replace the reasons the caller gave for denying a build review with what they left selected."""
    interaction = request.interaction
    assert interaction is not None
    actor = await _voter(request)
    if actor is None:
        return
    codes = cast("dict[str, Any]", interaction.data or {}).get("values", ())
    result = await request.client.application_for(actor).votes.give_reasons(vote_session_id, codes)
    if result.rejection is not None or result.session is None:
        await _refuse(request, result.rejection or VoteRejection.NOT_FOUND)
        return
    await request.client.refresh_posts("vote_session", str(vote_session_id))
    await request.replace(_ballot_view(result.session, result.session.ballot_of(actor)))


@votes.route("/{vote_session_id}/withdraw")
async def withdraw_vote(request: AppRequest, vote_session_id: int) -> None:
    """Remove the caller's ballot from an open session and update its cards."""
    bot = request.client
    snapshot = await bot.current_application().votes.get_session(vote_session_id)
    if snapshot is None:
        await _refuse(request, VoteRejection.NOT_FOUND)
        return
    actor = await _voter(request)
    if actor is None:
        return
    result = await bot.application_for(actor).votes.clear_vote(snapshot.id)
    if result.rejection is not None:
        await _refuse(request, result.rejection)
        return
    await bot.refresh_posts("vote_session", str(snapshot.id))
    await request.replace(text_node(tr(t"vote-mine-withdrawn = Vote withdrawn.")))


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
