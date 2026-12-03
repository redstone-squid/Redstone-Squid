"""The close control attached to generic poll cards.

The message containing the clicked control identifies the poll. Closing uses the
session's close authorization and reads an existing account without creating one.
The shared card label is fixed; personal replies use the caller's locale.
"""

from typing import TYPE_CHECKING, Any, cast

import discord

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.routes import AppRequest, AppRoutes
from squid.bot.ui import text_node
from squid.bot.voting.actors import describe_rejection, resolve_actor
from squid.core.actors import ActingContext, Actor
from squid.core.i18n import tr
from squid.core.voting.domain import VoteRejection, VoteSessionSnapshot

router = AppRoutes()


if TYPE_CHECKING:
    import squid.bot.app
    from squid.bot.voting.cog import VoteCog


polls = router.group("/polls")


def poll_controls() -> sl.semantic.Actions:
    """The control row an open poll's card ends with."""
    return sl.actions(
        sl.routed_action(
            tr(t"bot-voting-controls-close-poll = Close poll"), close_poll.custom_id(), key="close", tone=sl.Tone.DANGER
        ),
        key="poll.controls",
        overflow="menu",
    )


@polls.route("/close")
async def close_poll(request: AppRequest) -> None:
    """End a poll early, recounting its cards first and then tallying it where it stands."""
    authorized = await _authorize(request)
    if authorized is None:
        return
    snapshot, actor = authorized
    bot = request.client
    # Count reactions added while the bot was offline before the result is fixed. Reading
    # every voter can outlast Discord's three-second reply window, hence the deferral.
    vote_cog = cast("VoteCog | None", bot.get_cog("VoteCog"))
    await request.defer()
    result = await bot.services.votes.close(
        snapshot.id,
        recount=vote_cog.reactions.count_cards if vote_cog else None,
        context=ActingContext.for_actor(actor),
    )
    if result.rejection is not None or result.session is None:
        await _refuse(request, result.rejection or VoteRejection.NOT_FOUND)
        return
    await bot.refresh_posts("vote_session", str(result.session.id))
    if not result.just_closed:
        await request.respond(
            text_node(tr(t"poll-final-count-pending = The final count is pending.")), audience="personal"
        )
        return
    await request.respond(text_node(tr(t"bot-voting-controls-poll-closed = Poll closed.")), audience="personal")


async def _authorize(
    request: sd.Request[Any, squid.bot.app.RedstoneSquid],
) -> tuple[VoteSessionSnapshot, Actor] | None:
    """The session and actor behind a click, or `None` once the click has been refused."""
    interaction = request.interaction
    assert interaction is not None
    bot = interaction.client
    message = interaction.message
    if message is None or not isinstance(interaction.user, discord.Member):
        await _refuse(request, VoteRejection.WRONG_GUILD)
        return None

    snapshot = await bot.services.votes.get_session_for_message(message.id, context=ActingContext.current())
    if snapshot is None:
        await _refuse(request, VoteRejection.NOT_FOUND)
        return None

    account_id = await bot.account_ids.resolve(bot.services.accounts, interaction.user.id)
    actor = await resolve_actor(bot, interaction.user, account_id=account_id or 0)
    rejection = snapshot.can_close(actor)
    if rejection is not None:
        await _refuse(request, rejection)
        return None
    return snapshot, actor


async def _refuse(request: sd.Request[Any, Any], rejection: VoteRejection) -> None:
    await request.respond(
        text_node(describe_rejection(rejection)),
        audience="personal",
    )
