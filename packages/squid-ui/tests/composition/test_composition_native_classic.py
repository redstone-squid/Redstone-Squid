"""Classic content and exact embeds retain slots, resources, and authored policies."""

from datetime import UTC, datetime
from typing import Any

import pytest

import squid_ui as ui
import squid_ui.ext.html
from squid_ui.authoring.semantic import Document
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import ClassicLimits, DiscordAxis, EmbedLimits
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.primitives import nodes as native
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning import plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.errors import CompositionInfeasibleError, CompositionUnsupportedError
from squid_ui.planning.target import AdapterProfile, Target
from squid_ui.target_types import Axis

ADAPTER = AdapterProfile(DiscordAdapter, "native-classic", "1")
TARGET = classic_target(ADAPTER)


def test_card_metadata_and_attachment_cost_survive_shared_composition() -> None:
    asset = ui.file(b"image", filename="preview.png", media_type="image/png")
    instant = datetime(2026, 1, 1, tzinfo=UTC)
    card = native.Card(
        (native.Text("First"), native.Text("Second")),
        title="Title",
        url="https://example.com",
        fields=(native.CardField("Name", "Value", inline=True),),
        footer=native.CardFooter("Footer", "https://example.com/footer.png"),
        author=native.CardAuthor("Author", "https://example.com/author", "https://example.com/icon.png"),
        image=native.CardMedia("", "Image", asset.name),
        thumbnail=native.CardMedia("", "Thumb", asset.name),
        timestamp=instant,
        accent=0x123456,
    )
    result = plan(Document((card,), assets=(asset,)), target=TARGET, strict=True)
    assert result.certificate is CertificateScope.FAMILY
    (embed,) = result.scene.body.embeds
    assert embed == discord_scene.Embed(
        title="Title",
        url=card.url,
        description="First\n\nSecond",
        fields=(discord_scene.EmbedField(name="Name", value="Value", inline=True),),
        footer=discord_scene.EmbedFooter(text="Footer", icon_url="https://example.com/footer.png"),
        author=discord_scene.EmbedAuthor(
            name="Author", url="https://example.com/author", icon_url="https://example.com/icon.png"
        ),
        colour=0x123456,
        image=discord_scene.EmbedMedia(url=f"attachment://{asset.name}", description="Image", asset_name=asset.name),
        thumbnail=discord_scene.EmbedMedia(
            url=f"attachment://{asset.name}", description="Thumb", asset_name=asset.name
        ),
        timestamp=instant.isoformat(),
    )
    assert result.cost.get(Axis.ATTACHMENTS) == 1
    assert result.cost.get(DiscordAxis.EMBED_TEXT) == sum(
        map(len, ("Title", "First\n\nSecond", "Name", "Value", "Footer", "Author"))
    )


def test_a_truncated_card_shortens_each_slot_to_its_own_limit() -> None:
    card = native.Card(title="abcdefghij", fields=(native.CardField("Name", "abcdefghij"),)).truncate()
    target = classic_target(ADAPTER, limits=ClassicLimits(embeds=EmbedLimits(title=5, field_value=6)))
    result = plan(card, target=target)
    assert result.scene.body.embeds[0].title == "abcd…"
    assert result.scene.body.embeds[0].fields[0].value == "abcde…"
    assert len(result.report.events) == 2
    with pytest.raises(CompositionInfeasibleError):
        plan(card, target=target, strict=True)


def test_classic_native_structures_report_the_v2_capability_boundary() -> None:
    target: Target[Any, Any, Any, Any] = components_v2_target(ADAPTER)
    with pytest.raises(CompositionUnsupportedError) as error:
        plan(ui.paginated(native.Card(title="Title"), key="r", title="R"), target=target)
    assert "native classic embed on another target" in str(error.value.diagnostics)
