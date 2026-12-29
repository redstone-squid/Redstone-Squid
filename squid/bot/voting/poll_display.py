"""Parts of a poll card, shared by the composer's preview and published polls."""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence

from whenever import Instant

import squid_ui as ui
from squid.core.i18n import tr
from squid.core.voting.domain import RoleWeight, Voter, VoteSessionSnapshot, VoteVisibility
from squid_i18n import Text, mention
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.target_types import ComponentsV2Target

ANONYMOUS_REACTIONS = tr(t"vote-card-anonymous-reactions = Votes are anonymous. Your reaction disappears once counted.")
"""Explains why the reaction on a review or deletion vote vanishes, so voters do not assume it failed."""


def poll_card(
    question: str, author_discord_id: int | None, *body: ui.LayoutNode[ComponentsV2Target, Request] | None
) -> ui.semantic.Section[ComponentsV2Target, Request]:
    """Frame a poll's question, its author if they have a Discord identity, and the parts that apply to it."""
    author = None if author_discord_id is None else ui.mention(author_discord_id)
    return ui.section(
        author is not None and ui.note(tr(t"vote-card-poll-author = Poll by {author}")),
        *body,
        title=ui.heading(ui.plain(question)),
    )


def poll_choices(choices: Iterable[tuple[str, str, str]], details: Mapping[str, ui.TextLike] = {}) -> ui.semantic.Lines:
    """List choices in order from their keys, labels, and emojis.

    *details*, keyed like the choices, go on the line under a choice, such as its tally.
    """
    entries = []
    for key, label, emoji in choices:
        entry = ui.md(t"{ui.emoji_text(emoji)} **{label}**")
        if (detail := details.get(key)) is not None:
            entry = ui.md(t"{entry}\n{detail}")
        entries.append(entry)
    return ui.lines(*entries)


def poll_deadline(deadline: Instant) -> ui.semantic.Paragraph:
    """Say when voting ends, both relatively and as a date to plan around."""
    relative = ui.timestamp(deadline.to_stdlib(), style=ui.semantic.TimeStyle.RELATIVE)
    exact = ui.timestamp(deadline.to_stdlib())
    return ui.paragraph(tr(t"vote-card-poll-closes = Closes {relative} ({exact})"))


def poll_weights(weights: Sequence[RoleWeight]) -> ui.semantic.Note | None:
    """Tell voters which roles count for more or less, heaviest first, or nothing when every vote is equal."""
    if not weights:
        return None
    ordered = sorted(weights, key=lambda weight: weight.multiplier, reverse=True)
    roles = Text.join(
        ", ",
        (ui.md(t"{mention(weight.role_id, kind='role')} {format(weight.multiplier, 'g')}x") for weight in ordered),
    )
    return ui.note(tr(t"vote-card-poll-role-weights = Role weights: {roles}"))


def voting_instructions(visibility: VoteVisibility) -> ui.semantic.Note:
    """Explain how to vote on an open poll and what others will see of it."""
    match visibility:
        case VoteVisibility.VISIBLE_LIVE:
            how = tr(t"vote-card-poll-how-named = React to vote. Everyone can see who voted for what.")
        case VoteVisibility.ANONYMOUS_LIVE:
            how = tr(t"vote-card-poll-how-anonymous = Press a button to vote. Votes are anonymous.")
        case VoteVisibility.ANONYMOUS_HIDDEN:
            how = tr(
                t"vote-card-poll-how-hidden = Press a button to vote. Votes are anonymous, and results appear when the poll closes."
            )
    return ui.note(how)


def poll_options(snapshot: VoteSessionSnapshot) -> list[tuple[str, str, str]]:
    """List a poll's choices for `poll_choices`, with the emojis its owner guild selects them by.

    A network poll belongs to no guild, so it uses the emojis that apply everywhere.
    """
    assert snapshot.poll is not None
    menu = snapshot.menu
    return [
        (option.id, option.label or option.id, alias.emoji)
        for alias in menu.aliases_for_guild(snapshot.poll.guild_id or 0)
        if (option := menu.option(alias.option_id)) is not None
    ]


BAR_WIDTH = 20
"""Characters in a full result bar. With its numbers, it should fit one line on a phone."""

VOTER_LIMIT = 50
"""How many voters a card names, shared between its choices so a popular poll still fits in one message."""


def poll_tally(
    snapshot: VoteSessionSnapshot, discord_ids: Mapping[Voter, int] = {}
) -> list[ui.LayoutNode[ComponentsV2Target, Request]]:
    """The choices with each one's share, votes and visible voters, then the turnout."""
    choices = poll_options(snapshot)
    raw = snapshot.raw_tallies()
    turnout = sum(raw.values())
    limit = VOTER_LIMIT // len(choices)
    if not turnout:
        # Rows of zeroes say nothing a closed card's outcome or this line does not.
        empty = ui.note(tr(t"vote-card-poll-no-votes = No votes yet."))
        return [poll_choices(choices), *((empty,) if snapshot.is_open else ())]
    weighted = snapshot.weighted_tallies()
    total = sum(weighted.values())
    # Role weights only need explaining when they changed some option's total.
    show_weight = any(weighted.get(key, 0) != count for key, count in raw.items())
    voters: defaultdict[str, list[Text]] = defaultdict(list)
    if not snapshot.is_anonymous:
        for vote in snapshot.selections:
            if (discord_id := discord_ids.get(vote.voter)) is not None:
                voters[vote.option_id].append(ui.mention(discord_id))
    details: dict[str, ui.TextLike] = {}
    for key, _, _ in choices:
        score = weighted.get(key, 0)
        share = score / total if total else 0
        # Any vote shows, however small its share.
        filled = max(round(share * BAR_WIDTH), 1 if score else 0)
        # The closing | marks the full length and keeps Discord from trimming the padding.
        bar = ui.inline_code(f"{'█' * filled:<{BAR_WIDTH}}|")
        percent = format(share, ".0%")
        votes = vote_count(raw.get(key, 0))
        worth = format(score, "g")
        detail = ui.md(t"{bar} **{percent}** · {votes}")
        if show_weight and score:
            detail = tr(t"vote-card-poll-worth = {detail}, worth {worth}")
        if named := voters.get(key):
            shown = Text.join(", ", named[:limit])
            if (more := len(named) - limit) > 0:
                shown = tr(t"vote-card-poll-more-voters = {shown} and {more} more")
            detail = ui.md(t"{detail}{ui.subtext(shown)}")
        details[key] = detail
    summary = vote_count(turnout)
    return [poll_choices(choices, details), ui.note(tr(t"vote-card-poll-turnout = {summary} in total."))]


def vote_count(count: int) -> Text:
    """Say how many votes there are, such as "3 votes"."""
    return tr(t"""
        vote-card-poll-vote-count = {{ {count} ->
            [one] 1 vote
           *[other] {count} votes
        }}
        """)
