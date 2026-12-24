"""Community application service tests."""

from squid.core.community.application import RedstonerService
from squid.core.community.domain import RedstonerDecisionKind, RedstonerPolicy


def test_redstoner_grants_valid_post() -> None:
    service = RedstonerService(RedstonerPolicy(starboard_author_id=1, starboard_channel_id=2))

    result = service.evaluate(
        author_id=1,
        channel_id=2,
        mentioned_user_ids=[3],
        content="See https://discord.com/channels/4/5/6",
    )

    assert result.kind is RedstonerDecisionKind.GRANT
    assert result.member_id == 3
    assert result.source_message_url == "https://discord.com/channels/4/5/6"
