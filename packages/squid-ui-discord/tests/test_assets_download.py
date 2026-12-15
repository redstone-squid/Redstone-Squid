"""Visible downloads hoist assets without losing portable scene identity."""

import io
import threading
from typing import override

import discord
import pytest

import squid_ui as ui
import squid_ui.ext.discord
from squid_ui.authoring.semantic import DocumentLike
from squid_ui.ext.discord import DISCORD_V2_DPY27, Everyone, MessageRoot, delivery
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.rendering.v2 import V2Renderer
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import query
from squid_ui.runtime.definition import Component
from squid_ui.selectors import select as select_node


def _inline() -> ui.assets.Asset:
    return ui.assets.Asset("report", "report.txt", "text/plain", ui.assets.InlineAsset(b"full report"))


def test_discord_renderer_draws_an_attachment_file_or_url_link() -> None:
    inline = ui.planning.plan(ui.download(_inline(), label="Report", key="report-download"), target=DISCORD_V2_DPY27)
    inline_view = V2Renderer().view(inline.scene, plan=inline)
    assert query(inline_view, "File").exists()

    stored = ui.assets.Asset(
        "report", "report.txt", "text/plain", ui.assets.StoredAsset("https://example.com/report.txt")
    )
    linked = ui.planning.plan(ui.download(stored, label="Report", key="report-download"), target=DISCORD_V2_DPY27)
    linked_view = V2Renderer().view(linked.scene, plan=linked)
    link = query(linked_view, select_node(discord.ui.Button)).all()[0].node
    assert link.url == "https://example.com/report.txt"
    assert isinstance(link.parent, discord.ui.ActionRow)
    assert linked.scene.expect_body(discord_scene.ComponentsV2).children[-1] == discord_scene.Row(
        (discord_scene.Link(stored.name, "https://example.com/report.txt"),)
    )
    assert linked.cost.get(ui.Axis.COMPONENTS) == 3


class _DownloadComponent(Component[ComponentsV2Target]):
    def __init__(self, asset: ui.assets.Asset) -> None:
        self.asset = asset

    @override
    def render(self) -> DocumentLike[ComponentsV2Target]:
        return ui.download(self.asset, label="Report", key="report-download")


async def _send(message_root: MessageRoot) -> tuple[discord.ui.LayoutView, list[discord.File]]:
    delivered: list[tuple[discord.ui.LayoutView, list[discord.File]]] = []

    async def destination(payload: squid_ui.ext.discord.messages.payload.MessagePayload) -> delivery.DeliveryResult:
        # Materializing the files is the destination's job, so this is where an asset the
        # host never resolved is refused.
        delivered.append((payload.layout, payload.build_files()))
        return delivery.DeliveryResult(None, None)

    await message_root.send(destination)
    return delivered[0]


async def test_message_root_attaches_inline_bytes_and_does_not_attach_url_assets() -> None:
    _view, files = await _send(MessageRoot(_DownloadComponent(_inline()), access=Everyone(), timeout=None))
    assert len(files) == 1
    assert files[0].filename == "report.txt"
    assert files[0].fp.read() == b"full report"

    stored = ui.assets.Asset(
        "report", "report.txt", "text/plain", ui.assets.StoredAsset("https://example.com/report.txt")
    )
    view, linked_files = await _send(MessageRoot(_DownloadComponent(stored), access=Everyone(), timeout=None))
    assert linked_files == []
    assert any(isinstance(item, discord.ui.Button) and item.url for item in view.walk_children())


async def test_stream_delivery_reads_off_loop_and_replays_after_close() -> None:
    main_thread = threading.get_ident()
    read_threads: list[int] = []

    class Stream(io.BytesIO):
        @override
        def read(self, size: int | None = -1, /) -> bytes:
            read_threads.append(threading.get_ident())
            return super().read(size)

    stream = Stream(b"prefix-image")
    stream.seek(7)
    asset = ui.file(stream, filename="image.png")
    payload = squid_ui.ext.discord.rendering.render_static(
        ui.stack(ui.media(asset, key="preview"), ui.download(asset, key="download"))
    )
    assert read_threads == []
    first = await payload.prepare_files()
    try:
        assert len(first) == 1
        assert first[0].fp.read() == b"image"
        assert stream.tell() == 7
        assert read_threads and main_thread not in read_threads
        stream.close()
        second = await payload.prepare_files()
        try:
            assert second[0].fp.read() == b"image"
            assert second[0] is not first[0]
            assert len(read_threads) == 1
        finally:
            for file in second:
                file.close()
    finally:
        for file in first:
            file.close()


def test_different_files_cannot_share_an_attachment_name() -> None:
    document = ui.media(
        ui.media_item(b"first", filename="image.png"),
        ui.media_item(b"second", filename="image.png"),
        key="gallery",
    )
    with pytest.raises(ui.errors.LayoutInvariantError, match="share filename"):
        squid_ui.ext.discord.rendering.render_static(document)
