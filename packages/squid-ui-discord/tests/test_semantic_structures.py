"""Semantic structures select legal Discord representations."""

import pytest

import squid_ui as sl
from squid_ui import scene
from squid_ui.authoring.semantic import (
    Choice,
    Choices,
    Column,
    Details,
    Item,
    Items,
    Media,
    MediaItem,
    Paragraph,
    Table,
    TableRow,
)
from squid_ui.ext.discord import DISCORD_V2_DPY27
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.rendering import render_static
from squid_ui.interactions.ownership import Controlled
from squid_ui.planning import plan
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.runtime import PresentationState


async def _ignore(_event: object) -> None: ...


def test_items_switch_from_overview_to_focused_content_through_session_state() -> None:
    session = PresentationState()
    document = Items(
        "catalog",
        (
            Item("one", sl.semantic.ItemLabel("One"), (Paragraph("first detail"),), "first"),
            Item("two", sl.semantic.ItemLabel("Two"), (Paragraph("second detail"),), "second"),
        ),
    )
    overview = plan(document, target=DISCORD_V2_DPY27, session=session)
    session.set_node_value("catalog", "two")
    focused = plan(document, target=DISCORD_V2_DPY27, session=session)

    assert any(
        isinstance(node, discord_scene.Select)
        for node in overview.scene.expect_body(discord_scene.ComponentsV2).children
    )
    assert any(
        isinstance(node, discord_scene.Text) and "second detail" in node.content
        for node in focused.scene.expect_body(discord_scene.ComponentsV2).children
    )


def test_details_disclosure_is_presentation_state() -> None:
    session = PresentationState()
    document = Details("debug", sl.semantic.Summary("Debug details"), (Paragraph("hidden body"),))

    closed = plan(document, target=DISCORD_V2_DPY27, session=session)
    session.set_node_value("debug", value=True)
    opened = plan(document, target=DISCORD_V2_DPY27, session=session)

    assert not any(
        isinstance(node, discord_scene.Text) and "hidden body" in node.content
        for node in closed.scene.expect_body(discord_scene.ComponentsV2).children
    )
    assert any(
        isinstance(node, discord_scene.Text) and "hidden body" in node.content
        for node in opened.scene.expect_body(discord_scene.ComponentsV2).children
    )


def test_cross_page_multi_choice_requires_an_explicit_grouping_model() -> None:
    document = Choices(
        "many", tuple(Choice(str(index), str(index)) for index in range(36)), Controlled((), _ignore), maximum=2
    )

    with pytest.raises(CompositionInfeasibleError):
        plan(document, target=DISCORD_V2_DPY27)


def test_tables_and_media_choose_mechanical_target_shapes() -> None:
    table = Table(
        sl.semantic.Columns((Column("name", "Name"), Column("value", "Value"))),
        (TableRow("one", ("Alpha", "1")), TableRow("two", ("Beta", "2"))),
        "stats",
    )
    media = Media(tuple(MediaItem(str(index), f"https://example.invalid/{index}.png") for index in range(12)), "shots")

    table_scene = plan(table, target=DISCORD_V2_DPY27).scene
    media_scene = plan(media, target=DISCORD_V2_DPY27).scene

    table_text = table_scene.expect_body(discord_scene.ComponentsV2).children[0]
    assert isinstance(table_text, discord_scene.Text)
    assert table_text.content == "Name: Alpha\nValue: 1"
    galleries = [
        node
        for node in media_scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Gallery)
    ]
    assert sum(len(gallery.items) for gallery in galleries) == 12


@pytest.mark.parametrize("media_type", ["image/png", "video/mp4"])
def test_media_collects_assets_and_renders_attachment_previews(media_type: str) -> None:
    asset = sl.assets.Asset("preview", "preview.bin", media_type, sl.assets.InlineAsset(b"preview"))
    document = sl.stack(
        sl.media(sl.media_item(asset, description="Preview"), "https://example.invalid/image.png", key="media"),
        sl.download(asset, label="Save", key="save"),
    )
    result = plan(document, target=DISCORD_V2_DPY27)
    assert len(result.scene.assets) == 1
    assert result.asset("preview") == asset
    assert scene.Codec.loads(scene.Codec.dumps(result.scene)) == result.scene
    gallery = next(
        node
        for node in result.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Gallery)
    )
    assert gallery.items[0].asset_name == "preview.bin"
    assert any(
        item.url == "https://example.invalid/image.png"
        for node in result.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Gallery)
        for item in node.items
    )
    presentation = render_static(document)
    components = presentation.layout.to_components()
    assert components[0]["items"][0]["media"]["url"] == "attachment://preview.bin"
    assert components[0]["items"][0]["description"] == "Preview"
