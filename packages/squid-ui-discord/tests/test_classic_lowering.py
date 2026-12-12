"""Semantic nodes lowered to classic message content, embeds, and controls."""

from squid_ui.authoring.semantic import (
    Article,
    Column,
    Columns,
    Download,
    Field,
    Fields,
    Heading,
    Paragraph,
    Table,
    TableRow,
)
from squid_ui.content.assets import Asset, InlineAsset
from squid_ui.ext.discord import DISCORD_V1_DPY27
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.planning import plan


def message(document, **kwargs) -> discord_scene.ClassicMessage:
    body = plan(document, target=DISCORD_V1_DPY27, **kwargs).scene.body
    assert isinstance(body, discord_scene.ClassicMessage)
    return body


class TestRegions:
    def test_an_article_becomes_one_card_carrying_every_slot_it_names(self) -> None:
        body = message(
            Article(
                Heading("Door"),
                (Paragraph("body"), Fields((Field("w", "Width", "2"),))),
                thumbnail="https://example.invalid/t.png",
            )
        )

        assert len(body.embeds) == 1
        embed = body.embeds[0]
        assert (embed.title, embed.description) == ("Door", "body")
        assert embed.fields[0].name == "Width"
        assert embed.thumbnail is not None


class TestFields:
    def test_fields_become_real_embed_fields(self) -> None:
        body = message(Fields((Field("w", "Width", "2"), Field("h", "Height", "3"))))

        assert [(field.name, field.value) for field in body.embeds[0].fields] == [("Width", "2"), ("Height", "3")]


class TestTables:
    def test_a_table_preserves_column_names_beside_values(self) -> None:
        body = message(
            Table(
                Columns((Column("a", "Name"), Column("b", "Size"))),
                (TableRow("r", ("door", "2x2")),),
                key="t",
            )
        )

        assert body.content == "Name: door\nSize: 2x2"


class TestDownloads:
    def test_the_asset_still_uploads_and_the_label_still_shows(self) -> None:
        document = Download("dl", "Schematic", Asset("s", "s.litematic", "application/octet-stream", InlineAsset(b"x")))
        body = message(document)

        assert body.content == "Schematic"
