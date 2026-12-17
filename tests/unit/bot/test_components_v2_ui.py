"""Structural tests for the bot's semantic Components V2 workflows."""

from dataclasses import replace

import discord

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.submission.build_card import build_card, render_build_card
from squid.bot.ui import render_payload
from squid.bot.utils.web import MediaPreviewClient
from tests.support.build_editor import BuildEditor, example_door


async def test_build_card_renders_composable_v2_card() -> None:
    build = example_door()

    presentation = render_payload([await render_build_card(build, MediaPreviewClient())])
    payload = presentation.layout.to_components()

    assert presentation.layout.has_components_v2()
    assert payload[0]["type"] == discord.ComponentType.container.value
    assert "2x2 Door" in str(payload)
    assert "Observerless" in str(payload)
    assert "https://example.com/build.png" in str(payload)
    assert "https://discord.com/channels/1/2/3" in str(payload)
    assert "Original Discord message" in str(payload)
    assert "Submission ID: 7" in str(payload)


async def test_build_editor_commits_against_the_revision_it_presented() -> None:
    display_build = example_door()
    editor = BuildEditor(display_build)
    component = editor.screen
    assert component.workspace.prefill({"description": "Revised build description"}) is None

    async with sd.testing.stage(component) as staged:
        # A topic refresh must not advance the revision of the values being edited.
        component.projection.replace((replace(display_build, revision=99), ui.status("Latest card")))
        await staged.press("discard")
        assert not staged.is_enabled("review")
        await staged.press("local-undo")
        await staged.press("review")
        await staged.press("apply")
        # The save is final: the editor starts over from it with nothing to undo.
        assert staged.has_text("Changes saved.")
        assert staged.is_visible("local-undo")
        assert not staged.is_enabled("local-undo")
        assert not staged.is_visible("edit-undo")

    assert editor.runner.commands[0].expected[0].value == 1


def test_build_card_isolates_submitter_markdown() -> None:
    description = ">>> Uses *two* observers\n\nSecond paragraph with an unmatched **"
    build = replace(example_door(), description=description, miscellaneous_restrictions=["Locational With Fixes"])

    payload = render_payload([build_card(build)]).layout.to_components()
    contents = [child["content"] for child in payload[0]["components"] if "content" in child]
    assert any("*two*" in content and r"unmatched \*\*" in content for content in contents)
    assert "**Locational** with known fixes for each location." in contents
    assert any(content.endswith("Submission ID: 7") for content in contents)
