"""Translate Discord members into vote actors and localize vote refusals."""

from dataclasses import replace
from typing import TYPE_CHECKING

import discord

from squid.bot.ui import tr
from squid.core.actors import UserActor
from squid.core.permissions.domain.catalogue import (
    VOTE_NETWORK_CLOSE_ANY,
    VOTE_NETWORK_RECOUNT,
    VOTE_POLL_CLOSE_ANY,
    VOTE_POLL_RECOUNT,
)
from squid.core.voting.domain import Voter, VoteRejection, VoteSelection, VoteSessionSnapshot
from squid_ui.content.text import Text

if TYPE_CHECKING:
    import squid.bot.app

REJECTION_MESSAGES = {
    VoteRejection.NOT_FOUND: tr(t"vote-message-not-open = That message is not an open vote."),
    VoteRejection.CLOSED: tr(t"bot-voting-actors-that-vote-is-already-closed = That vote is already closed."),
    VoteRejection.NOT_ELIGIBLE: tr(t"vote-not-eligible = You cannot vote on this."),
    VoteRejection.BANNED: tr(
        t"vote-banned = You cannot vote on this because you are banned from the server that runs this vote."
    ),
    VoteRejection.OWN_REVIEW: tr(t"vote-own-review = You cannot vote on your own build or edit."),
    VoteRejection.INVALID_OPTION: tr(t"vote-option-unavailable = That option is not available on this vote."),
    VoteRejection.WRONG_GUILD: tr(t"vote-server-mismatch = That vote belongs to a different server."),
    VoteRejection.NOT_AUTHORIZED: tr(
        t"vote-poll-action-permission-denied = Only the poll creator or staff can do that."
    ),
}
"""One localizable sentence per typed rejection.

Keyed by the enum rather than formatted from it, so adding a rejection to the domain
fails the lookup here instead of leaking `not_eligible` into a user's channel.
"""


def describe_rejection(rejection: VoteRejection) -> Text:
    """Return the sentence that explains a typed rejection."""
    return REJECTION_MESSAGES[rejection]


async def resolve_actor(
    bot: squid.bot.app.RedstoneSquid, member: discord.Member, *, account_id: int | None
) -> UserActor:
    """Resolve the member's vote capabilities in one permission query.

    The caller supplies an account ID when the voter has one; None
    makes the member vote under their Discord ID. This function loads permissions
    and uses roles from the supplied member object; it does not create an account
    or refresh Discord membership.
    """
    subject = replace(await bot.actors.resolve(member, account_id=account_id), account_id=account_id)
    capabilities = (
        await bot.current_application().permissions.check(
            subject,
            *(
                VOTE_POLL_CLOSE_ANY,
                VOTE_POLL_RECOUNT,
                VOTE_NETWORK_CLOSE_ANY,
                VOTE_NETWORK_RECOUNT,
            ),
        )
    ).allowed_nodes
    return replace(subject, capabilities=capabilities)


def find_ballot(snapshot: VoteSessionSnapshot, actor: UserActor) -> tuple[UserActor, VoteSelection | None]:
    """Return the actor's ballot and the actor to withdraw it as.

    A ballot cast before the account existed stays under the Discord ID until the
    account votes in the session, so that ballot is withdrawn without the account.
    """
    selection = snapshot.selection_for(Voter.of(actor))
    if selection is None and actor.account_id is not None and actor.discord_user_id is not None:
        discord_actor = replace(actor, account_id=None)
        selection = snapshot.selection_for(Voter.of(discord_actor))
        if selection is not None:
            return discord_actor, selection
    return actor, selection
