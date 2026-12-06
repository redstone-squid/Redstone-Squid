"""Render vote snapshots into cards without fetching or editing Discord messages."""

import dataclasses
from collections.abc import Mapping
from typing import cast

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.ui import render_payload
from squid.bot.voting.controls import CHOICE_VERBS, vote_controls
from squid.bot.voting.poll_display import poll_choices, poll_question
from squid.core.voting.domain import VoteChoice, VoteOption, Voter, VoteSessionResult, VoteSessionSnapshot, VoteStatus
from squid_i18n import Text, discord_markup
from squid_ui.ext.discord import primitives
from squid_ui.ext.discord.target_types import ComponentsV2Target


def primary_emoji(snapshot: VoteSessionSnapshot, choice: VoteChoice, guild_id: int | None = None) -> str:
    """Return the first configured emoji for a vote choice in one guild."""
    menu = snapshot.menu
    return next(
        alias.emoji
        for alias in menu.aliases_for_guild(guild_id or 0)
        if (option := menu.option(alias.option_id)) is not None and option.choice is choice
    )


def _rows(snapshot: VoteSessionSnapshot, guild_id: int | None) -> list[tuple[VoteOption, str]]:
    """Return a poll's options with the emoji its owner guild selects them by.

    A poll drafted outside a guild has no aliases of its own, so it falls back to the
    unscoped aliases rather than to some arbitrary guild's palette.
    """
    menu = snapshot.menu
    return [
        (option, alias.emoji)
        for alias in menu.aliases_for_guild(guild_id or 0)
        if (option := menu.option(alias.option_id)) is not None
    ]


ANONYMOUS_REACTIONS = "Your reaction is removed once counted. Use My vote to check or withdraw it."
"""Explains why an anonymous vote's reaction vanishes, so voters do not assume it failed."""


def render_build_review(
    card: sl.LayoutNode[ComponentsV2Target, sd.Request],
    snapshot: VoteSessionSnapshot,
    guild_id: int | None,
    submission_url: str | None = None,
) -> sd.messages.payload.MessagePayload:
    """Compose a build card with the review vote state beneath it.

    The card arrives as IR rather than as a built container so the whole post is solved in
    one pass: the vote text competes for the display budget instead of being appended to an
    already-solved card and overflowing it.
    """
    # The vote state is Never: a review whose tallies were trimmed away is worse than a
    # review whose build description was.
    state: list[sl.LayoutNode[ComponentsV2Target, sd.Request]] = [sl.divider().keep_with_next()]
    if snapshot.status == "closed":
        result_label = {
            "approved": "Approved",
            "denied": "Denied",
            "cancelled": "Closed without a decision",
            "pending": "Closed without a decision",
        }[snapshot.result]
        state.append(sd.v2.text(sl.md(t"### {result_label} · final score {snapshot.net_votes:+g}")))
        instructions = None
    else:
        score, instructions = _threshold_progress(snapshot, guild_id)
        state.append(sd.v2.text(sl.md(t"### Review vote\n{score}")))
    if submission_url:
        state.append(sd.v2.text(sl.md(t"[View submission]({submission_url})")))
    if instructions is not None:
        # The instructions end the card, just above the reactions they describe.
        state.append(instructions)
    # Add vote state to the card's children to keep one container and one shared
    # display budget for build fields and voting instructions.
    if isinstance(card, sl.semantic.Section):
        post: sl.LayoutNode[ComponentsV2Target, sd.Request] = dataclasses.replace(
            card, children=(*card.children, *state)
        )
    elif isinstance(card, primitives.Panel):
        children = cast(tuple[sl.LayoutNode[ComponentsV2Target, sd.Request], ...], card.children)
        post = sd.v2.panel(*children, *state, accent=card.accent)
    else:
        # Other node types have no container children to extend.
        post = sl.stack(card, *state)
    return render_payload([post, *vote_controls(snapshot)])


def _threshold_progress(snapshot: VoteSessionSnapshot, guild_id: int | None = None) -> tuple[Text, sl.semantic.Note]:
    """Describe an open threshold vote: its net score and where it closes, then how to vote.

    The session closes on the net score, so the card leads with that rather than with
    each side's total, which would suggest either side races to its own threshold.
    """
    # Threshold kinds always carry both thresholds; only generic polls leave them unset.
    assert snapshot.pass_threshold is not None
    assert snapshot.fail_threshold is not None
    approve_verb, deny_verb = (
        CHOICE_VERBS[snapshot.kind][VoteChoice.APPROVE],
        CHOICE_VERBS[snapshot.kind][VoteChoice.DENY],
    )
    approve = sl.emoji_text(primary_emoji(snapshot, VoteChoice.APPROVE, guild_id))
    deny = sl.emoji_text(primary_emoji(snapshot, VoteChoice.DENY, guild_id))
    score = sl.md(
        t"**Score {snapshot.net_votes:+g}** · passes at {snapshot.pass_threshold:+d}, "
        t"fails at {snapshot.fail_threshold:+d} · "
        t"{snapshot.upvotes:g} {approve_verb}, {snapshot.downvotes:g} {deny_verb}"
    )
    instructions = sl.note(
        sl.md(t"React with {approve} to {approve_verb} or {deny} to {deny_verb}. {ANONYMOUS_REACTIONS}")
    )
    return score, instructions


def render_delete_log(snapshot: VoteSessionSnapshot, target_content: str) -> sd.messages.payload.MessagePayload:
    """Render the card asking whether a logged message should be deleted.

    The logged message comes first: voters judge it before they read the tally.
    """
    content = discord_markup(target_content)
    body = sl.md(t"**Log content**\n{content}")
    # Compare enum members rather than their string values: `status == "closed"` is true at
    # runtime for a StrEnum but reads as a non-overlapping comparison to a type checker, which
    # then treats every branch below `pending` as unreachable.
    match snapshot.result if snapshot.status is VoteStatus.CLOSED else VoteSessionResult.PENDING:
        case VoteSessionResult.PENDING:
            title = "Delete this log?"
            score, instructions = _threshold_progress(snapshot)
            state = (sl.paragraph(score), instructions)
            accent_colour = sl.Tone.WARNING
        case result:
            title, accent_colour = {
                VoteSessionResult.APPROVED: ("Log deleted by vote", sl.Tone.SUCCESS),
                VoteSessionResult.DENIED: ("Log kept by vote", sl.Tone.DANGER),
            }.get(result, ("Deletion vote closed without a decision", sl.Tone.NEUTRAL))
            state = (sl.paragraph(sl.md(t"**Final score {snapshot.net_votes:+g}**")),)
    # Only the logged message may shrink: a card without its tally cannot be voted on.
    card = sl.section(sl.paragraph(body).truncate(), *state, title=title, accent=accent_colour)
    return render_payload([card, *vote_controls(snapshot)])


def render_generic_poll(
    snapshot: VoteSessionSnapshot,
    voter_discord_ids: Mapping[Voter, int] = {},
) -> sd.messages.payload.MessagePayload:
    """Render a user-created poll, honouring its visibility setting.

    *voter_discord_ids* maps a voter to the snowflake to mention it by; voters it omits,
    such as accounts without a Discord identity, are not named. An open poll carries its
    own close control; a closed one stays readable as a record.
    """
    poll = snapshot.poll
    assert poll is not None
    card = sl.section(*_poll_body(snapshot, voter_discord_ids), title=poll_question(poll.question))
    return render_payload([card, *vote_controls(snapshot)])


def _poll_body(
    snapshot: VoteSessionSnapshot, voter_discord_ids: Mapping[Voter, int]
) -> list[sl.LayoutNode[ComponentsV2Target, sd.Request]]:
    """The poll's choices and state, from the tally down to how to vote or what won."""
    poll = snapshot.poll
    assert poll is not None
    match snapshot.status:
        case VoteStatus.VOID:
            return [sl.status("Poll voided.")]
        case VoteStatus.REVIEW:
            return [
                sl.status(
                    sl.md(t"Voting paused · Awaiting review. Staff can use /poll-review with poll ID {snapshot.id}.")
                )
            ]
        case VoteStatus.COUNTING:
            return [sl.status("Voting paused · Counting votes")]
        case _:
            pass

    rows = _rows(snapshot, poll.guild_id)
    choices = [(option.id, option.label or option.id, emoji) for option, emoji in rows]
    closes = sl.timestamp(poll.deadline.to_stdlib(), style=sl.semantic.TimeStyle.RELATIVE)
    if not snapshot.shows_tallies:
        how = t"Results are revealed when the poll closes. {ANONYMOUS_REACTIONS}"
        return [poll_choices(choices), sl.note(sl.md(t"React with an option's emoji to vote. {how}\nCloses {closes}."))]

    raw = snapshot.raw_tallies()
    weighted = snapshot.weighted_tallies()
    total = sum(weighted.values())
    # Role weights only need explaining when they changed some option's total.
    show_weight = any(weighted.get(key, 0) != count for key, count in raw.items())
    details: dict[str, sl.TextLike] = {}
    for option, _ in rows:
        count = raw.get(option.id, 0)
        score = weighted.get(option.id, 0)
        share = score / total if total else 0
        votes = "1 vote" if count == 1 else f"{count} votes"
        detail = sl.md(
            t"**{score:g} weighted** · {votes} · {share:.0%}" if show_weight else t"**{votes}** · {share:.0%}"
        )
        voters = [
            sl.mention(discord_id)
            for vote in snapshot.selections
            if vote.option_id == option.id and (discord_id := voter_discord_ids.get(vote.voter)) is not None
        ]
        if not snapshot.is_anonymous and voters:
            detail = sl.md(t"{detail} · {Text.join(', ', voters)}")
        details[option.id] = detail
    nodes: list[sl.LayoutNode[ComponentsV2Target, sd.Request]] = [poll_choices(choices, details)]

    if snapshot.status is not VoteStatus.CLOSED:
        how = "Voters are shown by name." if not snapshot.is_anonymous else ANONYMOUS_REACTIONS
        nodes.append(sl.note(sl.md(t"React with an option's emoji to vote. {how}\nCloses {closes}.")))
        return nodes

    best = max(weighted.values(), default=0)
    winners = [option.label or option.id for option in snapshot.menu.options if weighted.get(option.id, 0) == best]
    outcome = (
        "No votes" if not weighted else f"Tie: {', '.join(winners)}" if len(winners) > 1 else f"Winner: {winners[0]}"
    )
    nodes.append(sl.status(sl.md(t"Poll closed — {outcome}"), emphasis=sl.semantic.Emphasis.STRONG))
    if poll.voting_ended_at is not None:
        ended = sl.timestamp(poll.voting_ended_at.to_stdlib(), style=sl.semantic.TimeStyle.RELATIVE)
        closed = sl.md(t"Closed {ended}.")
        # A poll that closed well after its deadline, such as after a review, says when it was due.
        if (poll.voting_ended_at - poll.deadline).total("minutes") >= 15:
            closed = sl.md(t"{closed} Scheduled for {sl.timestamp(poll.deadline.to_stdlib())}.")
        nodes.append(sl.note(closed))
    return nodes
