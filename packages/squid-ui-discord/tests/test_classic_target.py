"""The classic Discord target: its limits, its capabilities, and its exact primitives."""

import pytest

import squid_ui as sl
from squid_ui.ext.discord import DISCORD_V1_DPY27
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import CLASSIC_LIMITS
from squid_ui.ext.discord.primitives import (
    Card,
    CardAuthor,
    CardField,
    CardFooter,
    CardMedia,
    Content,
    Gallery,
    Panel,
    Text,
)
from squid_ui.planning import plan
from squid_ui.planning.errors import CompositionInfeasibleError, CompositionUnsupportedError


def body(document, target=DISCORD_V1_DPY27) -> discord_scene.ClassicMessage:
    resolved = plan(document, target=target).scene.body
    assert isinstance(resolved, discord_scene.ClassicMessage)
    return resolved


class TestClassicShape:
    def test_a_card_becomes_one_embed_with_every_slot_it_was_given(self) -> None:
        message = body(
            Card(
                title="Piston door",
                url="https://example.invalid/door",
                children=(Text("first block"), Text("second block")),
                fields=(CardField("Width", "2", inline=True),),
                footer=CardFooter("by squid", "https://example.invalid/f.png"),
                author=CardAuthor("Redstone Squid", "https://example.invalid"),
                accent=0x00FF00,
                image=CardMedia("https://example.invalid/i.png", "the door"),
                thumbnail=CardMedia("https://example.invalid/t.png"),
            )
        )
        embed = message.embeds[0]

        assert embed.title == "Piston door"
        assert embed.description == "first block\n\nsecond block"
        assert embed.fields == (discord_scene.EmbedField(name="Width", value="2", inline=True),)
        assert embed.footer is not None and embed.footer.text == "by squid"
        assert embed.author is not None and embed.author.name == "Redstone Squid"
        assert embed.colour == 0x00FF00
        assert embed.image is not None and embed.image.description == "the door"


class TestGating:
    def test_a_v2_container_has_no_classic_form_and_says_so(self) -> None:
        for node in (Panel(children=(Text("x"),)), Gallery(("https://example.invalid/a.png",))):
            with pytest.raises(CompositionUnsupportedError):
                plan(node, target=DISCORD_V1_DPY27)  # pyright: ignore[reportArgumentType]  # pyrefly: ignore[bad-argument-type]


class TestLocalCaps:
    def test_a_field_value_over_its_cap_names_the_field_and_the_cap(self) -> None:
        with pytest.raises(CompositionInfeasibleError) as error:
            plan(Card(fields=(CardField("n", "x" * 2000),)), target=DISCORD_V1_DPY27)
        assert "embed.field_value" in str(error.value.diagnostics)


class TestIndependentTextPools:
    def test_filling_the_embed_pool_leaves_content_untouched(self) -> None:
        """The two pools are separate message fields; Discord charges them separately."""
        cards = [Card(children=(Text("x" * 1500),)) for _ in range(4)]
        message = body([Content("@here " + "y" * 1900), *cards])

        assert message.content is not None
        assert len(message.content) == 1907  # includes the mention-neutralizing character
        assert sum(len(embed.description or "") for embed in message.embeds) <= CLASSIC_LIMITS.embed_text


class TestPagedRegions:
    def test_a_paged_region_plans_against_the_classic_component_budget(self) -> None:
        """`sl.paged` is not mode-gated, so the region breaker may not read a V2-only cap."""
        document = sl.paginated(
            *(sl.paragraph(f"{index}: " + "x" * 10) for index in range(6)),
            key="report",
            title="Report",
        )

        assert isinstance(plan(document, target=DISCORD_V1_DPY27).scene.body, discord_scene.ClassicMessage)
