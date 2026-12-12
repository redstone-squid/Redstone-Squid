"""Classic message drawing and payload validation before delivery."""

import discord
import pytest

from squid_ui import scene
from squid_ui.authoring.semantic import Actions, Link, Note, Paragraph
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.discord import classic
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.inspection import audit_classic_payload
from squid_ui.ext.discord.rendering.classic import ClassicRenderer


def _document(body: discord_scene.ClassicMessage) -> scene.Scene[discord_scene.ClassicMessage]:
    return scene.Scene(scene.Codec.protocol, "discord.components-v1", 1, body)


def link(label: str = "Docs") -> discord_scene.Link:
    return discord_scene.Link(label, "https://example.invalid")


class TestDrawing:
    def test_a_classic_document_draws_the_whole_message(self) -> None:
        presentation = classic.render_static([Paragraph("A 2x2 flush door."), Note("by squid")])

        assert presentation.content == "A 2x2 flush door.\n-# by squid"
        assert presentation.embeds == ()

    def test_controls_become_a_real_view_with_explicit_rows(self) -> None:
        """Not a `LayoutView`: an ActionRow-only one would still flag the message V2."""
        presentation = classic.render_static(
            [Paragraph("hi"), Actions((Link("d", "Docs", "https://example.invalid"),), key="k")]
        )
        view = presentation.view

        assert isinstance(view, discord.ui.View)
        assert not isinstance(view, discord.ui.LayoutView)
        assert view.has_components_v2() is False
        assert [item.row for item in view.children] == [0]


class TestMalformedScenes:
    def test_a_row_mixing_a_select_with_buttons_is_refused(self) -> None:
        body = discord_scene.ClassicMessage(
            rows=(discord_scene.ClassicRow((discord_scene.Select((discord_scene.Option("a", "a"),), "act"), link())),)
        )

        with pytest.raises(DrawInvariantError, match="mixes a select with other controls"):
            ClassicRenderer().draw(_document(body))


class TestPayloadAudit:
    """Check invalid payloads the SDK can construct and valid payloads the audit must accept."""

    def test_the_aggregate_overrun_discordpy_accepts_is_caught(self) -> None:
        embeds = [discord.Embed(description="x" * 1500) for _ in range(5)]

        assert all(len(embed) == 1500 for embed in embeds)  # discord.py is perfectly happy
        problems = audit_classic_payload(content=None, embeds=embeds, view=None)

        assert any("embed text totals 7500 characters" in problem for problem in problems)

    def test_duplicate_custom_ids_in_one_message_are_caught(self) -> None:
        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(label="a", custom_id="same", row=0))
        view.add_item(discord.ui.Button(label="b", custom_id="same", row=1))

        problems = audit_classic_payload(content=None, embeds=[], view=view)

        assert any("appears twice" in problem for problem in problems)


class TestRendererAudit:
    def test_the_renderer_refuses_to_return_an_illegal_payload(self) -> None:
        body = discord_scene.ClassicMessage(embeds=tuple(discord_scene.Embed(description="x" * 1500) for _ in range(5)))

        with pytest.raises(DrawInvariantError, match="embed text totals 7500"):
            ClassicRenderer().draw(_document(body))
