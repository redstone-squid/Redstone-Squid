"""Render vote snapshots into cards without fetching or editing Discord messages."""

import dataclasses
import json
from collections import defaultdict
from collections.abc import Mapping

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.catalogue.build_label import build_label
from squid.bot.submission.parse import format_dimensions
from squid.bot.ui import render_payload, truncate_display_text, user_inline_text
from squid.bot.voting.controls import CHOICE_VERBS, vote_controls
from squid.bot.voting.poll_display import poll_choices, poll_question
from squid.core.builds.application.durations import TimeUnit
from squid.core.builds.models import Build
from squid.core.i18n import tr
from squid.core.voting.domain import (
    BuildEditVoteTarget,
    VoteChoice,
    VoteOption,
    Voter,
    VoteSessionResult,
    VoteSessionSnapshot,
    VoteStatus,
)
from squid_i18n import NUMBER, Text, current_localization, discord_markup, md_tr
from squid_ui.ext.discord import Request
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


ANONYMOUS_REACTIONS = tr(
    t"vote-card-anonymous-reactions = Your reaction is removed once counted. Use My vote to check or withdraw it."
)
"""Explains why an anonymous vote's reaction vanishes, so voters do not assume it failed."""


def render_build_review(
    card: ui.LayoutNode[ComponentsV2Target, Request],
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
    state: list[ui.LayoutNode[ComponentsV2Target, Request]] = [ui.divider().keep_with_next()]
    if snapshot.status == "closed":
        result_label = {
            "approved": tr(t"vote-card-approved = Approved"),
            "denied": tr(t"vote-card-denied = Denied"),
            "cancelled": tr(t"vote-card-no-decision = Closed without a decision"),
            "pending": tr(t"vote-card-no-decision = Closed without a decision"),
        }[snapshot.result]
        final_score = format(snapshot.net_votes, "+g")
        if snapshot.decided_by_staff:
            state.append(
                ui.paragraph(md_tr(t"vote-card-staff-result = ### {result_label} by staff · score {final_score}"))
            )
        else:
            state.append(ui.paragraph(md_tr(t"vote-card-result = ### {result_label} · final score {final_score}")))
        instructions = None
    else:
        score, instructions = _threshold_progress(snapshot, guild_id)
        state.append(ui.paragraph(md_tr(t"vote-card-review-heading = ### Review vote\n    {score}")))
    if submission_url:
        state.append(ui.paragraph(md_tr(t"vote-card-submission-link = [View submission]({submission_url})")))
    if instructions is not None:
        # The instructions end the card, just above the reactions they describe.
        state.append(instructions)
    # Add vote state to the card's children to keep one container and one shared
    # display budget for build fields and voting instructions.
    if isinstance(card, ui.semantic.Section):
        post: ui.LayoutNode[ComponentsV2Target, Request] = dataclasses.replace(card, children=(*card.children, *state))
    else:
        # Other node types have no container children to extend.
        post = ui.stack(card, *state)
    return render_payload([post, *vote_controls(snapshot)], localization=current_localization())


def render_build_edit(build: Build, target: BuildEditVoteTarget) -> ui.semantic.Section[ComponentsV2Target, Request]:
    """Compose a proposed edit: the build it changes, the submitter's reason, then each change.

    Only the change list may shrink; the full diff is on the submission's web page.
    """
    lines = [
        ui.md(t"**{_edit_field_label(field)}**: {before} → {after}")
        for field, before, after in target.changes
        for before, after in [_edit_values(field, before, after)]
    ]
    reason = (ui.quote(user_inline_text(target.comment)).truncate(),) if target.comment else ()
    return ui.section(
        ui.paragraph(ui.md(t"**{build_label(build)}**")),
        *reason,
        ui.paragraph(Text.join("\n", lines)).truncate(),
        title=tr(t"build-edit-vote-title = Proposed edit"),
        accent=None,
    )


def _edit_field_label(field: str) -> Text:
    """Name a field of the build edit document; an `_approximate` flag is named after its value."""
    if field.endswith("_approximate"):
        base = _edit_field_label(field.removesuffix("_approximate"))
        return tr(t"build-edit-field-approximate = {base} is approximate")
    labels = {
        "display_name": tr(t"build-edit-field-display-name = Name"),
        "description": tr(t"build-edit-field-description = Description"),
        "credits": tr(t"build-edit-field-credits = Credits"),
        "dimensions": tr(t"build-edit-field-dimensions = Build dimensions"),
        "door_dimensions": tr(t"build-edit-field-door-dimensions = Door size"),
        "reported_volume": tr(t"build-edit-field-reported-volume = Volume"),
        "normal_opening_time": tr(t"build-edit-field-opening = Opening time"),
        "normal_closing_time": tr(t"build-edit-field-closing = Closing time"),
        "visible_opening_time": tr(t"build-edit-field-visible-opening = Visible opening time"),
        "visible_closing_time": tr(t"build-edit-field-visible-closing = Visible closing time"),
        "version_spec": tr(t"build-edit-field-versions = Versions"),
        "links": tr(t"build-edit-field-links = Links"),
        "details_verified": tr(t"build-edit-field-verified = Details checked"),
        "draft_files": tr(t"build-edit-field-files = Files"),
    }
    return labels.get(field) or Text(field.replace("_", " ").capitalize())


def _edit_values(field: str, before: object, after: object) -> tuple[Text, Text]:
    """Format both sides of a change alike; timings share one unit so they compare at a glance."""
    if field.endswith("_time") and isinstance(before, int | None) and isinstance(after, int | None):
        unit = TimeUnit.for_timings((before, after))
        return (
            Text("—") if before is None else unit.text(before),
            Text("—") if after is None else unit.text(after),
        )
    return _edit_value(field, before), _edit_value(field, after)


def _edit_value(field: str, value: object) -> Text:
    if value is None or value == [] or value == "":
        return Text("—")
    if isinstance(value, bool):
        return tr(t"vote-card-yes = Yes") if value else tr(t"vote-card-no = No")
    if field.endswith("dimensions") and isinstance(value, list) and len(value) == 3:
        return Text(format_dimensions(tuple(side if isinstance(side, int) else None for side in value)))
    if field == "reported_volume" and isinstance(value, int):
        return tr(t"build-edit-volume = {value} blocks")
    if isinstance(value, list) and all(isinstance(item, dict) for item in value):
        # Credits name people and links carry a URL; other entries fall back to JSON below.
        names = [name for item in value if isinstance(name := item.get("name") or item.get("url"), str)]
        if len(names) == len(value):
            return user_inline_text(truncate_display_text(", ".join(names), 140))
    if isinstance(value, list) and all(isinstance(item, str | int) for item in value):
        return user_inline_text(truncate_display_text(", ".join(map(str, value)), 140))
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return user_inline_text(truncate_display_text(text, 140))


def _threshold_progress(snapshot: VoteSessionSnapshot, guild_id: int | None = None) -> tuple[Text, ui.semantic.Note]:
    """Describe an open threshold vote: its net score and where it closes, then how to vote.

    The session closes on the net score, so the card leads with that rather than with
    each side's total, which would suggest either side races to its own threshold. The
    quorum is mentioned only while it is unmet.
    """
    # Threshold kinds always carry thresholds; only generic polls leave them unset.
    thresholds = snapshot.thresholds
    assert thresholds is not None
    approve_verb, deny_verb = (
        CHOICE_VERBS[snapshot.kind][VoteChoice.APPROVE],
        CHOICE_VERBS[snapshot.kind][VoteChoice.DENY],
    )
    approve = ui.emoji_text(primary_emoji(snapshot, VoteChoice.APPROVE, guild_id))
    deny = ui.emoji_text(primary_emoji(snapshot, VoteChoice.DENY, guild_id))
    net = format(snapshot.net_votes, "+g")
    pass_score = format(thresholds.pass_threshold, "+d")
    fail_score = format(thresholds.fail_threshold, "+d")
    upvotes = format(snapshot.upvotes, "g")
    downvotes = format(snapshot.downvotes, "g")
    score = md_tr(
        t"vote-card-threshold-score = **Score {net}** · passes at {pass_score}, fails at {fail_score} · {upvotes} {approve_verb}, {downvotes} {deny_verb}"
    )
    if (missing := thresholds.quorum - len(snapshot.selections)) > 0:
        quorum = md_tr(
            t"""vote-card-quorum = {{ {NUMBER(missing)} ->
                [one] Needs {NUMBER(missing)} more voter before the score can decide it.
               *[other] Needs {NUMBER(missing)} more voters before the score can decide it.
            }}"""
        )
        score = Text.join("\n", (score, quorum))
    anonymous = ANONYMOUS_REACTIONS
    instructions = ui.note(
        md_tr(
            t"vote-card-threshold-instructions = React with {approve} to {approve_verb} or {deny} to {deny_verb}. {anonymous}"
        )
    )
    return score, instructions


def render_delete_log(snapshot: VoteSessionSnapshot, target_content: str) -> sd.messages.payload.MessagePayload:
    """Render the card asking whether a logged message should be deleted.

    The logged message comes first: voters judge it before they read the tally.
    """
    content = discord_markup(target_content)
    body = md_tr(t"vote-card-log-content = **Log content**\n    {content}")
    # Compare enum members rather than their string values: `status == "closed"` is true at
    # runtime for a StrEnum but reads as a non-overlapping comparison to a type checker, which
    # then treats every branch below `pending` as unreachable.
    match snapshot.result if snapshot.status is VoteStatus.CLOSED else VoteSessionResult.PENDING:
        case VoteSessionResult.PENDING:
            title = tr(t"vote-card-delete-question = Delete this log?")
            score, instructions = _threshold_progress(snapshot)
            state = (ui.paragraph(score), instructions)
            accent_colour = ui.Tone.WARNING
        case result:
            title, accent_colour = {
                VoteSessionResult.APPROVED: (tr(t"vote-card-log-deleted = Log deleted by vote"), ui.Tone.SUCCESS),
                VoteSessionResult.DENIED: (tr(t"vote-card-log-kept = Log kept by vote"), ui.Tone.DANGER),
            }.get(result, (tr(t"vote-card-log-no-decision = Deletion vote closed without a decision"), ui.Tone.NEUTRAL))
            final_score = format(snapshot.net_votes, "+g")
            state = (ui.paragraph(md_tr(t"vote-card-log-final-score = **Final score {final_score}**")),)
    # Only the logged message may shrink: a card without its tally cannot be voted on.
    card = ui.section(ui.paragraph(body).truncate(), *state, title=title, accent=accent_colour)
    return render_payload([card, *vote_controls(snapshot)], localization=current_localization())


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
    card = ui.section(*_poll_body(snapshot, voter_discord_ids), title=poll_question(poll.question))
    return render_payload([card, *vote_controls(snapshot)], localization=current_localization())


def _poll_body(
    snapshot: VoteSessionSnapshot, voter_discord_ids: Mapping[Voter, int]
) -> list[ui.LayoutNode[ComponentsV2Target, Request]]:
    """The poll's choices and state, from the tally down to how to vote or what won."""
    poll = snapshot.poll
    assert poll is not None
    poll_id = snapshot.id
    match snapshot.status:
        case VoteStatus.VOID:
            return [ui.status(tr(t"vote-card-poll-void = Poll voided."))]
        case VoteStatus.REVIEW:
            return [
                ui.status(
                    tr(
                        t"vote-card-poll-paused = Voting paused · Awaiting review. Staff can use /poll-review with poll ID {poll_id!s}."
                    )
                )
            ]
        case VoteStatus.COUNTING:
            return [ui.status(tr(t"vote-card-poll-counting = Voting paused · Counting votes"))]
        case _:
            pass

    rows = _rows(snapshot, poll.guild_id)
    choices = [(option.id, option.label or option.id, emoji) for option, emoji in rows]
    closes = ui.timestamp(poll.deadline.to_stdlib(), style=ui.semantic.TimeStyle.RELATIVE)
    if not snapshot.shows_tallies:
        anonymous = ANONYMOUS_REACTIONS
        how = tr(t"vote-card-poll-reveal = Results are revealed when the poll closes. {anonymous}")
        return [
            poll_choices(choices),
            ui.note(md_tr(t"vote-card-poll-vote = React with an option's emoji to vote. {how}\n    Closes {closes}.")),
        ]

    raw = snapshot.raw_tallies()
    weighted = snapshot.weighted_tallies()
    total = sum(weighted.values())
    # Role weights only need explaining when they changed some option's total.
    show_weight = any(weighted.get(key, 0) != count for key, count in raw.items())
    mentions: defaultdict[str, list[Text]] = defaultdict(list)
    if voter_discord_ids and not snapshot.is_anonymous:
        for vote in snapshot.selections:
            if (discord_id := voter_discord_ids.get(vote.voter)) is not None:
                mentions[vote.option_id].append(ui.mention(discord_id))
    details: dict[str, ui.TextLike] = {}
    for option, _ in rows:
        count = raw.get(option.id, 0)
        score = weighted.get(option.id, 0)
        share = score / total if total else 0
        votes = tr(t"""
            vote-card-poll-vote-count = {{ {count} ->
                [one] 1 vote
               *[other] {count} votes
            }}
            """)
        percent = format(share, ".0%")
        weighted_score = format(score, "g")
        detail = (
            md_tr(t"vote-card-poll-weighted = **{weighted_score} weighted** · {votes} · {percent}")
            if show_weight
            else ui.md(t"**{votes}** · {percent}")
        )
        if voters := mentions.get(option.id):
            detail = ui.md(t"{detail} · {Text.join(', ', voters)}")
        details[option.id] = detail
    nodes: list[ui.LayoutNode[ComponentsV2Target, Request]] = [poll_choices(choices, details)]

    if snapshot.status is not VoteStatus.CLOSED:
        how = (
            tr(t"vote-card-poll-voters-visible = Voters are shown by name.")
            if not snapshot.is_anonymous
            else ANONYMOUS_REACTIONS
        )
        nodes.append(
            ui.note(md_tr(t"vote-card-poll-vote = React with an option's emoji to vote. {how}\n    Closes {closes}."))
        )
        return nodes

    best = max(weighted.values(), default=0)
    winners = [option.label or option.id for option in snapshot.menu.options if weighted.get(option.id, 0) == best]
    nominees = ", ".join(winners)
    winner = winners[0] if winners else ""
    outcome = (
        tr(t"vote-card-poll-empty = No votes")
        if not weighted
        else tr(t"vote-card-poll-tie = Tie: {nominees}")
        if len(winners) > 1
        else tr(t"vote-card-poll-winner = Winner: {winner}")
    )
    nodes.append(
        ui.status(tr(t"vote-card-poll-closed = Poll closed — {outcome}"), emphasis=ui.semantic.Emphasis.STRONG)
    )
    if poll.voting_ended_at is not None:
        ended = ui.timestamp(poll.voting_ended_at.to_stdlib(), style=ui.semantic.TimeStyle.RELATIVE)
        closed = tr(t"vote-card-poll-ended = Closed {ended}.")
        # A poll that closed well after its deadline, such as after a review, says when it was due.
        if (poll.voting_ended_at - poll.deadline).total("minutes") >= 15:
            due = ui.timestamp(poll.deadline.to_stdlib())
            closed = tr(t"vote-card-poll-due = {closed} Scheduled for {due}.")
        nodes.append(ui.note(closed))
    return nodes
