"""Structural tests for the bot's semantic Components V2 workflows."""

from dataclasses import replace
from typing import override
from unittest.mock import MagicMock

import discord
import pytest

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.submission import build_card as build_card_module
from squid.bot.submission.build_card import render_build_card
from squid.bot.submission.ui.build_edit import BuildEditScreen
from squid.bot.ui import render_payload
from squid.bot.utils.web import MediaPreviewClient
from squid.core.builds.application import BuildService
from squid.core.builds.application.edits import build_target
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.models import Build, BuildLink, Door
from squid.core.edits.domain import Revision, RevisionConflictError
from squid.core.messages.domain import MessageRef
from squid_ui.ext.discord.testing import (
    AsyncCallRecorder,
)
from tests.support.build_edit_runner import BuildEditRecorder, build_edit_actor, edit_workspace
from tests.support.discord import FakeClient
from tests.support.services import bot_application
from tests.support.tags import assign_tags, official_tag


class EditRecorder(BuildService):
    def __init__(self, build: Build, *, conflict: bool = False) -> None:
        self.runner = BuildEditRecorder(
            build,
            error=RevisionConflictError(Revision(build_target(build.id or 7), build.revision), 2) if conflict else None,
        )

    @override
    async def get(self, build_id: int) -> Build:
        assert build_id == self.runner.build.id
        return self.runner.build


@pytest.fixture
def display_build() -> Build:
    build = Door(
        id=7,
        submission_status=BuildStatus.PENDING,
        width=5,
        height=6,
        depth=7,
        door_width=2,
        door_height=2,
        door_depth=1,
        orientation="Door",
        credits=name_credits(["Builder"], legacy=True),
        version_spec="1.20+",
        versions=["Java 1.20"],
        links=[BuildLink(url="https://example.com/build.png", media_type="image")],
        extra_info={},
        source_messages=(MessageRef(id=3, guild_id=1, channel_id=2),),
    )
    return assign_tags(build, official_tag("Regular", "pattern"), official_tag("Observerless", "component"))


@pytest.mark.asyncio
async def test_build_card_renders_composable_v2_card(display_build: Build) -> None:
    build = display_build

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


async def test_build_editor_commits_against_the_revision_it_presented(
    display_build: Build, monkeypatch: pytest.MonkeyPatch
) -> None:
    builds = EditRecorder(display_build)
    workspace = edit_workspace(display_build)
    assert workspace.prefill({"description": "Revised build description"}) is None
    component = BuildEditScreen(
        display_build,
        FakeClient.serving(bot_application(builds=builds, edits=builds.runner)),
        workspace,
        actor=build_edit_actor,
        authorize=AsyncCallRecorder(result=True),
        render_build=MagicMock(return_value=sl.status("updated")),
        refresh_posts=AsyncCallRecorder(),
    )

    async with sd.testing.stage(component) as ui:
        # A topic refresh must not advance the revision of the values being edited.
        component.projection.replace((replace(display_build, revision=99), sl.status("Latest card")))
        await ui.press("review")
        await ui.press("apply")
        await ui.press("close")
        assert await component.wait() == sd.Completed(display_build.id)
        assert ui.root.finished

    assert builds.runner.commands[0].expected[0].value == 1
    assert component.saved is True


def test_build_card_isolates_submitter_markdown(display_build: Build) -> None:
    description = ">>> Uses *two* observers\n\nSecond paragraph with an unmatched **"
    build = replace(display_build, description=description, miscellaneous_restrictions=["Locational With Fixes"])

    payload = render_payload([build_card_module.build_card(build)]).layout.to_components()
    contents = [child["content"] for child in payload[0]["components"] if "content" in child]
    assert any("*two*" in content and r"unmatched \*\*" in content for content in contents)
    assert "**Locational** with known fixes for each location." in contents
    assert any(content.endswith("Submission ID: 7") for content in contents)
