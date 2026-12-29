"""Parts of a poll card, shared by the composer's preview and published polls."""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from enum import Enum, auto

from whenever import Instant

import squid_ui as ui
from squid.bot.ui import render_payload, truncate_display_text, user_markdown, user_markdown_paragraph
from squid.core.i18n import tr
from squid.core.voting.domain import (
    RoleWeight,
    Voter,
    VoteSelection,
    VoteSessionSnapshot,
    VoteVisibility,
)
from squid_i18n import Text, mention
from squid_ui.errors import LayoutError
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.planning.resources import ResourceCost
from squid_ui.target_types import Axis

ANONYMOUS_REACTIONS = tr(t"vote-card-anonymous-reactions = Votes are anonymous. Your reaction disappears once counted.")
"""Explains why the reaction on a review vanishes, so voters do not assume it failed."""


def poll_card(
    question: str,
    description: str,
    author_discord_id: int | None,
    edited: ui.LayoutNode[ComponentsV2Target, Request] | None,
    *body: ui.LayoutNode[ComponentsV2Target, Request] | None,
    whole: bool = False,
) -> ui.semantic.Section[ComponentsV2Target, Request]:
    """Frame a poll's wording, its author if they have a Discord identity, and the parts that apply to it.

    A crowded card shortens the description to fit in one message, unless it must stay *whole*.
    """
    author = None if author_discord_id is None else ui.mention(author_discord_id)
    return ui.section(
        author is not None and ui.note(tr(t"vote-card-poll-author = Poll by {author}")),
        edited,
        bool(description)
        and (ui.paragraph(user_markdown(description)) if whole else user_markdown_paragraph(description)),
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


def voting_instructions(visibility: VoteVisibility, *, multiple_choice: bool = False) -> ui.semantic.Note:
    """Explain how to vote on an open poll and what others will see of it."""
    match visibility, multiple_choice:
        case VoteVisibility.VISIBLE_LIVE, False:
            how = tr(t"vote-card-poll-how-react = React to vote.")
        case VoteVisibility.VISIBLE_LIVE, True:
            how = tr(t"vote-card-poll-how-react-many = React with every choice you want.")
        case _, False:
            how = tr(t"vote-card-poll-how-press = Press a button to vote.")
        case _:
            how = tr(t"vote-card-poll-how-pick = Press Vote to pick as many choices as you want.")
    seen = {
        VoteVisibility.VISIBLE_LIVE: tr(t"vote-card-poll-seen-named = Everyone can see who voted for what."),
        VoteVisibility.ANONYMOUS_LIVE: tr(t"vote-card-poll-seen-anonymous = Votes are anonymous."),
        VoteVisibility.ANONYMOUS_HIDDEN: tr(
            t"vote-card-poll-seen-hidden = Votes are anonymous, and results appear when the poll closes."
        ),
    }[visibility]
    return ui.note(tr(t"vote-card-poll-instructions = {how} {seen}"))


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

VOTER_LIMITS = (10, 6, 3, 1, 0)
"""How many voters a card names under each choice. It uses the first number that fits in one message."""


_VOTER_NAME_LIMIT = 22
"""A name takes no more room than the mention it stands in for."""


def voter_names(snapshot: VoteSessionSnapshot, discord_ids: Mapping[Voter, int]) -> Mapping[str, list[Text]]:
    """Name the voters under each choice, as a mention or else by their public name.

    Someone with neither, such as a voter with a hidden profile, is left out.
    """
    names: defaultdict[str, list[Text]] = defaultdict(list)
    for vote in snapshot.selections:
        if (discord_id := discord_ids.get(vote.voter)) is not None:
            names[vote.option_id].append(ui.mention(discord_id))
        elif vote.name:
            names[vote.option_id].append(Text(ui.plain(truncate_display_text(vote.name, _VOTER_NAME_LIMIT))))
    return names


def name_voters(
    card: Callable[[int], ui.LayoutNode[ComponentsV2Target, Request]],
) -> ui.LayoutNode[ComponentsV2Target, Request]:
    """Show the first *card* that fits in one message, given how many voters to name under each choice.

    A card that names any should keep its description whole, so that names are dropped first.
    """
    return ui.fallback(*map(card, VOTER_LIMITS))


def poll_tally(
    snapshot: VoteSessionSnapshot, discord_ids: Mapping[Voter, int] = {}, *, voter_limit: int = 0
) -> list[ui.LayoutNode[ComponentsV2Target, Request]]:
    """The choices with each one's share, votes and up to *voter_limit* visible voters, then the turnout."""
    choices = poll_options(snapshot)
    raw = snapshot.raw_tallies()
    if not snapshot.selections:
        # Rows of zeroes say nothing a closed card's outcome or this line does not.
        empty = ui.note(tr(t"vote-card-poll-no-votes = No votes yet."))
        return [poll_choices(choices), *((empty,) if snapshot.is_open else ())]
    weighted = snapshot.weighted_tallies()
    # Out of everyone who voted, so the shares of a multiple-choice poll can add up to more than 100%.
    total = snapshot.weighted_turnout
    # Role weights only need explaining when they changed some option's total.
    show_weight = any(weighted.get(key, 0) != count for key, count in raw.items())
    voters = {} if snapshot.is_anonymous or not voter_limit else voter_names(snapshot, discord_ids)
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
        if named := voters.get(key, ())[:voter_limit]:
            shown = Text.join(", ", named)
            if (more := raw[key] - len(named)) > 0:
                shown = tr(t"vote-card-poll-more-voters = {shown} and {more} more")
            detail = ui.md(t"{detail}{ui.subtext(shown)}")
        details[key] = detail
    summary = vote_count(snapshot.turnout)
    turnout = (
        poll_voters(snapshot.turnout)
        if snapshot.multiple_choice
        else tr(t"vote-card-poll-turnout = {summary} in total.")
    )
    return [poll_choices(choices, details), ui.note(turnout)]


def poll_voters(count: int) -> Text:
    """Say how many people voted in a multiple-choice poll, whose votes for each choice add up to more."""
    return tr(t"""
        vote-card-poll-voters = {{ {count} ->
            [one] 1 person voted. They could pick more than one choice.
           *[other] {count} people voted. They could pick more than one choice.
        }}
        """)


def vote_count(count: int) -> Text:
    """Say how many votes there are, such as "3 votes"."""
    return tr(t"""
        vote-card-poll-vote-count = {{ {count} ->
            [one] 1 vote
           *[other] {count} votes
        }}
        """)


class CardFit(Enum):
    """Whether a poll's card fits in one message once every choice has votes, without naming voters."""

    WHOLE = auto()
    SHORTENED = auto()
    """Only with a shorter description."""
    TOO_LONG = auto()

    @classmethod
    def of(cls, snapshot: VoteSessionSnapshot) -> CardFit:
        """Measure an open or drafted poll, whatever votes it has so far."""
        poll = snapshot.poll
        assert poll is not None
        weight = 1.5 if poll.role_weights else 1.0
        voted = replace(
            snapshot,
            selections=tuple(
                VoteSelection(Voter.account(number), poll.guild_id, option.id, None, weight)
                for number, option in enumerate(snapshot.menu.options, 1)
            ),
        )
        card = poll_card(
            poll.question,
            poll.description,
            None,
            None,
            *poll_tally(voted),
            poll_deadline(poll.deadline),
            voting_instructions(poll.visibility, multiple_choice=poll.multiple_choice),
            poll_weights(poll.role_weights),
        )
        for fit, strict in ((cls.WHOLE, True), (cls.SHORTENED, False)):
            try:
                render_payload([card], strict=strict, reservation=_CARD_GROWTH)
            except LayoutError:
                continue
            return fit
        return cls.TOO_LONG


_CARD_GROWTH = ResourceCost({Axis.DISPLAY_TEXT: 250})
"""Room for the author, an edit mark, larger vote counts and a longer translation."""

CARD_SHORTENED = tr(
    t"poll-length-shortened = This poll is too long for one message, so its description will be cut short on the card. Shorten the question, description or choices to show it all."
)
CARD_TOO_LONG = tr(
    t"poll-length-too-long = This poll is too long to post in one message. Shorten the question, description or choices."
)
