"""Parts of a poll card, shared by the composer's preview and published polls."""

from collections.abc import Iterable, Mapping

from whenever import Instant

import squid_ui as ui
from squid.core.i18n import tr
from squid.core.voting.domain import VoteVisibility
from squid_i18n import md_tr
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.target_types import ComponentsV2Target

ANONYMOUS_REACTIONS = tr(
    t"vote-card-anonymous-reactions = Votes are anonymous, so your reaction is removed once counted. Use My vote to check or withdraw it."
)
"""Explains why an anonymous vote's reaction vanishes, so voters do not assume it failed."""


def poll_card(
    question: str, *body: ui.LayoutNode[ComponentsV2Target, Request]
) -> ui.semantic.Section[ComponentsV2Target, Request]:
    """Frame a poll's question and the parts that apply to it, in reading order."""
    return ui.section(*body, title=ui.heading(ui.plain(question)))


def poll_choices(choices: Iterable[tuple[str, str, str]], details: Mapping[str, ui.TextLike] = {}) -> ui.semantic.Lines:
    """List choices in order from their keys, labels, and emojis.

    *details*, keyed like the choices, puts small print under a choice, such as its tally.
    """
    entries = []
    for key, label, emoji in choices:
        entry = ui.md(t"{ui.emoji_text(emoji)} **{label}**")
        if (detail := details.get(key)) is not None:
            entry = ui.md(t"{entry}{ui.subtext(detail)}")
        entries.append(entry)
    return ui.lines(*entries)


def poll_deadline(deadline: Instant) -> ui.semantic.Paragraph:
    """Say when voting ends, both relatively and as a date to plan around."""
    relative = ui.timestamp(deadline.to_stdlib(), style=ui.semantic.TimeStyle.RELATIVE)
    exact = ui.timestamp(deadline.to_stdlib())
    return ui.paragraph(tr(t"vote-card-poll-closes = Closes {relative} ({exact})"))


def voting_instructions(visibility: VoteVisibility) -> ui.semantic.Note:
    """Explain how to vote on an open poll and what others will see of it."""
    match visibility:
        case VoteVisibility.VISIBLE_LIVE:
            seen = tr(t"vote-card-poll-voters-visible = Everyone can see who voted for what.")
        case VoteVisibility.ANONYMOUS_LIVE:
            seen = ANONYMOUS_REACTIONS
        case VoteVisibility.ANONYMOUS_HIDDEN:
            anonymous = ANONYMOUS_REACTIONS
            seen = tr(t"vote-card-poll-reveal = Results appear when the poll closes. {anonymous}")
    return ui.note(md_tr(t"vote-card-poll-how = React below to vote. You have one vote and can change it. {seen}"))
