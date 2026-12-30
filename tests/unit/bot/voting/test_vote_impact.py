"""Who can open the record comparison from a review card."""

from typing import cast, override
from unittest.mock import Mock

import discord
import pytest

import squid_ui.ext.discord as sd
from squid.bot.routes import AppRequest
from squid.bot.submission.ui.impact import vote_impact
from squid.core.builds.application import BuildQueryService
from squid.core.builds.models import Build, OtherBuild
from squid.core.voting.domain import BuildVoteTarget, VoteStatus
from squid_ui.ext.discord.testing import InteractionHarness
from tests.support.discord import make_layout_bot
from tests.support.services import bot_application
from tests.support.voting import build_snapshot
from tests.unit.bot.posts.test_build_destinations import Previews
from tests.unit.bot.posts.test_vote_renderer import VoteRecorder


class BuildQueries(BuildQueryService):
    def __init__(self) -> None:
        pass

    @override
    async def get(self, build_id: int) -> Build | None:
        return OtherBuild(id=build_id)


@pytest.mark.parametrize(
    ("sees_channel", "status", "opens"),
    [(True, VoteStatus.OPEN, True), (False, VoteStatus.OPEN, False), (True, VoteStatus.CLOSED, False)],
)
async def test_an_open_review_is_compared_for_whoever_sees_its_card(
    sees_channel: bool, status: VoteStatus, opens: bool
) -> None:
    channel = Mock(spec=discord.TextChannel, id=200)
    channel.permissions_for.return_value = discord.Permissions(view_channel=sees_channel)
    guild = channel.guild = Mock(spec=discord.Guild, id=10)
    guild.get_channel_or_thread.side_effect = {200: channel}.get
    votes = VoteRecorder(build_snapshot(status=status, target=BuildVoteTarget(7)))
    interaction = InteractionHarness(user_id=70).source
    interaction.guild = guild
    interaction.guild_id = guild.id
    interaction.locale = "en-US"
    bot = make_layout_bot(
        application=bot_application(votes=votes, build_queries=BuildQueries(), record_previews=Previews())
    )
    interaction.client = bot
    async with bot.ui.running():
        await vote_impact(cast(AppRequest, await sd.request(interaction)), 12)
        sent = [
            call.kwargs["view"].to_components()
            for send in (
                interaction.response.send_message,
                interaction.followup.send,
                interaction.edit_original_response,
            )
            for call in send.await_args_list
        ]

    assert ("If approved" in str(sent)) is opens
    assert ("closed or unavailable" in str(sent)) is not opens
