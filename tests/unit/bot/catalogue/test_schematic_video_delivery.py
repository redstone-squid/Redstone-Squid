"""Completed videos are attached privately without repeating an acknowledged upload."""

from typing import cast
from unittest.mock import AsyncMock, Mock

import discord
import pytest

import squid_ui.ext.discord as sd
from squid.bot.catalogue.schematics.tools import SchematicTools
from squid.core.actors import ActingContext, UserActor
from squid.core.schematics.application.services import SchematicService
from squid.core.schematics.application.video_service import SchematicVideoService, VideoStatus
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.testing import InteractionHarness
from tests.support.discord import FakeClient
from tests.support.grants import grants
from tests.support.services import bot_application


@pytest.fixture
def delivery() -> tuple[SchematicTools, Mock, Mock]:
    service = Mock(spec=SchematicVideoService)
    service.get_video = AsyncMock(return_value=VideoStatus(id=41, build_id=7, schematic_id=1, status="succeeded"))
    service.open_video_content = AsyncMock(return_value=b"mp4")
    service.public_base_url = "https://squid.example"
    schematics = Mock(spec=SchematicService)
    schematics.videos = service
    client = FakeClient.serving(bot_application(schematics=schematics))
    client.open = Mock(wraps=client.open)  # type: ignore[method-assign]
    component = SchematicTools(7, client=client, grants=grants())
    request = Mock(spec=Request)
    request.interaction = Mock(filesize_limit=100)
    request.interaction.is_expired.return_value = False
    request.respond = AsyncMock()
    request.client = Mock()
    request.client.actors.acting_context = AsyncMock(return_value=ActingContext.direct(UserActor(account_id=10)))
    return component, request, service


async def test_completed_video_is_attached_once_and_privately(delivery: tuple[SchematicTools, Mock, Mock]) -> None:
    component, request, service = delivery
    assert await component._deliver_video(request, 41)
    assert await component._deliver_video(request, 41)
    request.respond.assert_awaited_once()
    assert request.respond.call_args.kwargs["audience"] == "personal"
    (context,) = cast(Mock, component._client.open).call_args.args
    assert context.effective == UserActor(account_id=10)
    service.open_video_content.assert_awaited_once_with(41)


async def test_oversized_video_uses_private_link(delivery: tuple[SchematicTools, Mock, Mock]) -> None:
    component, request, _ = delivery
    request.interaction.filesize_limit = 1
    assert await component._deliver_video(request, 41)
    assert "files" not in request.respond.call_args.kwargs
    assert request.respond.call_args.kwargs["audience"] == "personal"


async def test_failed_upload_can_retry_from_the_stored_result(delivery: tuple[SchematicTools, Mock, Mock]) -> None:
    component, request, service = delivery
    request.respond.side_effect = OSError("transport failed")
    with pytest.raises(OSError, match="transport failed"):
        await component._deliver_video(request, 41)
    request.respond.side_effect = None
    assert await component._deliver_video(request, 41)
    assert service.open_video_content.await_count == 2


async def test_automatic_delivery_sends_a_visible_video_followup(
    delivery: tuple[SchematicTools, Mock, Mock], monkeypatch: pytest.MonkeyPatch
) -> None:
    component, _, service = delivery
    service.get_video.side_effect = [
        VideoStatus(id=41, build_id=7, schematic_id=1, status="running"),
        VideoStatus(id=41, build_id=7, schematic_id=1, status="succeeded"),
    ]
    client = Mock(spec=discord.Client)
    client.actors = Mock(acting_context=AsyncMock(return_value=ActingContext.direct(UserActor(account_id=10))))
    runtime = sd.install(client)
    scope = runtime.scope(object())
    interaction = InteractionHarness(client=client)
    interaction.source.filesize_limit = 100
    request = await scope.request(interaction.source)
    await interaction.response.send_message("Video queued", ephemeral=True)
    monkeypatch.setattr("squid.bot.catalogue.schematics.tools.anyio.sleep", AsyncMock())

    try:
        await component._follow_video(request, 41)

        assert service.get_video.await_count == 2
        assert len(interaction.followup.send.records) == 1
        sent = interaction.followup.send.records[0].kwargs
        assert sent["ephemeral"] is True
        assert sent["files"][0].filename == "build-7-simulation.mp4"
        galleries = [item for item in sent["view"].walk_children() if isinstance(item, discord.ui.MediaGallery)]
        assert len(galleries) == 1
        assert galleries[0].items[0].media.url == "attachment://build-7-simulation.mp4"
        assert 41 in component._delivered_videos
    finally:
        await scope.close()
