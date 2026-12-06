"""The controls an open poll's card carries."""

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.voting.rendering import render_build_review, render_generic_poll
from squid.core.voting.domain import VoteSessionResult, VoteStatus, VoteVisibility
from tests.support.voting import build_snapshot, poll_snapshot


def _custom_ids(payload: sd.messages.payload.MessagePayload) -> list[str]:
    """Every clickable custom id on a card, in render order.

    A dynamic item is not a `Button` — it wraps one — so the children are matched on
    carrying a custom id rather than on their type.
    """
    return [custom_id for child in payload.layout.walk_children() if (custom_id := getattr(child, "custom_id", None))]


def test_an_open_anonymous_poll_card_offers_my_vote_then_close() -> None:
    """Pin canonical IDs for new cards; route tests separately preserve legacy aliases."""
    assert _custom_ids(render_generic_poll(poll_snapshot())) == ["ui:/votes/mine", "ui:/polls/close"]


def test_a_visible_poll_keeps_reactions_so_it_needs_no_my_vote() -> None:
    visible = poll_snapshot(visibility=VoteVisibility.VISIBLE_LIVE)

    assert _custom_ids(render_generic_poll(visible)) == ["ui:/polls/close"]


def test_an_open_build_review_offers_my_vote() -> None:
    payload = render_build_review(sl.section("Build", accent=None), build_snapshot(), None)

    assert _custom_ids(payload) == ["ui:/votes/mine"]


def test_a_closed_poll_card_has_nothing_left_to_click() -> None:
    closed = poll_snapshot(status=VoteStatus.CLOSED, result=VoteSessionResult.APPROVED)

    assert _custom_ids(render_generic_poll(closed)) == []
