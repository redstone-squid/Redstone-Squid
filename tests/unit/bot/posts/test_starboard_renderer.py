"""Which mirrors a starboard entry keeps, and where mature posts may go."""

from unittest.mock import AsyncMock, Mock

import discord
import pytest

from squid.bot.app import MessageLookup
from squid.bot.posts.renderer import KeptPost
from squid.bot.posts.starboard_renderer import StarboardEntryRenderer
from squid.bot.starboard.visibility import hidden_from_readers, unsafe_nsfw


@pytest.mark.parametrize("destination_nsfw", [False, True])
def test_mature_posts_only_reach_mature_channels(destination_nsfw: bool) -> None:
    source = Mock(spec=discord.TextChannel, is_nsfw=Mock(return_value=True))
    destination = Mock(spec=discord.TextChannel, is_nsfw=Mock(return_value=destination_nsfw))
    assert unsafe_nsfw(source, destination) is not destination_nsfw


@pytest.mark.parametrize(
    ("source_readers", "destination_readers", "sources", "hidden"),
    [
        pytest.param({"everyone", "staff"}, {"everyone", "staff"}, (), False, id="open to everyone"),
        pytest.param({"staff"}, {"everyone", "staff"}, (), True, id="staff messages stay out of a public board"),
        pytest.param({"staff"}, {"everyone", "staff"}, (30,), False, id="an admin chose the staff channel"),
        pytest.param({"staff"}, {"staff"}, (), False, id="a staff board shows staff messages"),
    ],
)
def test_a_board_shows_private_messages_only_to_their_readers_or_when_chosen(
    source_readers: set[str], destination_readers: set[str], sources: tuple[int, ...], hidden: bool
) -> None:
    def channel(channel_id: int, readers: set[str]) -> Mock:
        return Mock(
            spec=discord.TextChannel,
            id=channel_id,
            guild=Mock(roles=["everyone", "staff"], default_role="everyone"),
            permissions_for=lambda role: Mock(view_channel=role in readers),
        )

    assert hidden_from_readers(channel(30, source_readers), channel(20, destination_readers), sources) is hidden


@pytest.mark.parametrize(
    ("gone", "link_deletes", "live", "kept"),
    [
        pytest.param(False, True, {20}, [KeptPost(20)], id="unreadable source keeps its mirror"),
        pytest.param(False, True, set(), [], id="unreadable source gets no new mirror"),
        pytest.param(True, True, {20}, [], id="deleted source removes a linked mirror"),
        pytest.param(True, False, {20}, [KeptPost(20)], id="deleted source keeps an unlinked mirror"),
    ],
)
async def test_only_a_deleted_source_removes_a_mirror(
    gone: bool, link_deletes: bool, live: set[int], kept: list[KeptPost]
) -> None:
    config = Mock(link_deletes=link_deletes, required=1, required_remove=0, channel_id=20)
    state = Mock(config=config, entry=Mock(score=5.0), origin=Mock(present=True))
    starboards = Mock(entry_state=AsyncMock(return_value=state), mark_origin_deleted=AsyncMock())
    bot = Mock(
        current_application=Mock(return_value=Mock(starboards=starboards)),
        lookup_message=AsyncMock(return_value=MessageLookup(None, gone=gone)),
    )

    assert list(await StarboardEntryRenderer(bot).desired("1:100", live) or ()) == kept
