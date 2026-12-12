"""Structural tests for the bot's semantic Components V2 workflows."""

from dataclasses import replace
from typing import override
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.catalogue.search.results import SearchScreen
from squid.bot.routes import ScreenUnavailable
from squid.bot.submission import build_card as build_card_module
from squid.bot.submission.build_card import BuildCard, render_build_card
from squid.bot.submission.ui.build_edit import BuildEditScreen
from squid.bot.submission.ui.source_preview import preview_build_source
from squid.bot.ui import render_payload
from squid.bot.utils.web import MediaPreviewClient
from squid.core.actors import ActingContext
from squid.core.builds.application import BuildService
from squid.core.builds.application.edits import build_target
from squid.core.builds.application.ports import BuildSchematicSummary
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.models import Build, BuildLink, Door
from squid.core.edits.domain import Revision, RevisionConflictError
from squid.core.media.application.build_media import PublishedBuildMedia, PublishedMediaItem
from squid.core.messages.domain import MessageRef
from squid.core.records.domain import RecordCriterion
from squid.core.search.application import SearchService
from squid.core.search.application.fields import FieldRegistry
from squid.core.search.application.results import BuildSearchHit, RecordSearchHit, SearchPage
from squid.core.search.domain import SearchRequest
from squid_ui.ext.discord.delivery import DeliveryResult
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.testing import (
    AsyncCallRecorder,
    commit_render,
    delivered_to,
    message_harness,
)
from squid_ui.selectors import select
from tests.support.build_edit_runner import BuildEditRecorder, build_edit_actor, edit_workspace
from tests.support.catalogue import catalogue_name
from tests.support.discord import FakeClient, make_layout_bot
from tests.support.services import bot_application
from tests.support.tags import assign_tags, official_tag


class SearchRecorder(SearchService):
    def __init__(self) -> None:
        self.calls: list[SearchRequest] = []

    @override
    async def search(self, request: SearchRequest, *, registry: FieldRegistry | None = None) -> SearchPage:
        self.calls.append(request)
        raise AssertionError("the seeded first page must not be fetched again")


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


@pytest.mark.parametrize("can_read", [True, False])
async def test_source_preview_respects_channel_access_and_sends_a_private_card(can_read: bool) -> None:
    channel = MagicMock(spec=discord.TextChannel)
    channel.guild.fetch_member = AsyncMock()
    channel.permissions_for.return_value = discord.Permissions(view_channel=True, read_message_history=can_read)
    channel.fetch_message = AsyncMock()
    channel.fetch_message.return_value.content = "Original **source** " + "x" * 400
    channel.fetch_message.return_value.jump_url = "https://discord.com/channels/1/2/3"
    request = MagicMock()
    request.client.get_or_fetch_messageable_channel = AsyncMock(return_value=channel)
    request.respond = AsyncMock()

    if not can_read:
        with pytest.raises(ScreenUnavailable):
            await preview_build_source.function(request, channel_id=2, message_id=3)
        channel.fetch_message.assert_not_awaited()
        request.respond.assert_not_awaited()
        return

    await preview_build_source.function(request, channel_id=2, message_id=3)

    channel.fetch_message.assert_awaited_once_with(3)
    response = request.respond.await_args
    assert response is not None
    assert response.kwargs["audience"] == "personal"
    payload = render_payload([response.args[0]]).layout.to_components()
    assert payload[0]["type"] == discord.ComponentType.container.value
    assert r"Original \\*\\*source\\*\\*" in str(payload)
    assert "…" in str(payload)
    assert "x" * 300 not in str(payload)


@pytest.mark.parametrize("status", [BuildStatus.APPROVED, BuildStatus.PENDING])
async def test_build_card_displays_retained_media_only_on_approved_builds(
    display_build: Build, status: BuildStatus, discord_screen_context: ActingContext
) -> None:
    display_build.submission_status = status
    images = [f"https://example.com/v1/builds/7/media/{index}/content" for index in range(12)]
    media = AsyncMock(spec=PublishedBuildMedia)
    media.gallery.return_value = [PublishedMediaItem("image", url, None, None) for url in images]

    card = await render_build_card(display_build, MediaPreviewClient(), published_media=media)
    components = list(render_payload([card]).layout.walk_children())

    if status is BuildStatus.PENDING:
        media.gallery.assert_not_awaited()
        assert images[0] not in str(render_payload([card]).layout.to_components())
    else:
        media.gallery.assert_awaited_once_with(display_build)
        assert [item.media.url for item in components if isinstance(item, discord.ui.Thumbnail)] == images[:1]
        gallery_urls = [
            entry.media.url for item in components if isinstance(item, discord.ui.MediaGallery) for entry in item.items
        ]
        assert gallery_urls[:11] == images[1:]


def _thumbnails(view: discord.ui.LayoutView) -> list[str]:
    return [item.media.url for item in view.walk_children() if isinstance(item, discord.ui.Thumbnail)]


@pytest.mark.parametrize("fails", [False, True])
async def test_a_live_build_card_shows_its_text_first_and_edits_in_media(display_build: Build, fails: bool) -> None:
    image = "https://i.imgur.com/YQ2b2aO.jpg"
    display_build.links = [BuildLink(url="https://imgur.com/a/SYA1OuC", media_type="image")]
    previews = AsyncMock(spec=MediaPreviewClient)
    previews.get.return_value = {"image": image, "video": None}
    # A failing gallery read is not absorbed by the card itself, so it reaches the boundary.
    gallery = AsyncMock(spec=PublishedBuildMedia)
    gallery.gallery.side_effect = RuntimeError("storage down")
    if fails:
        display_build.submission_status = BuildStatus.APPROVED
    message = message_harness()
    sent: list[discord.ui.LayoutView] = []

    async def destination(payload: MessagePayload) -> DeliveryResult:
        sent.append(payload.layout)
        return await delivered_to(message)(payload)

    card = BuildCard(display_build, previews, published_media=gallery)
    root = make_layout_bot().ui.mount(card, access=sd.Owner(7), timeout=300)
    await root.send(destination)

    assert _thumbnails(sent[0]) == []
    assert any("Submission ID: 7" in text for text in sd.testing.payload_texts(sent[0]))
    edits = message.edit.await_args_list
    assert [_thumbnails(call.kwargs["view"]) for call in edits] == ([] if fails else [[image]])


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


async def test_closing_build_editor_cancels_without_saving(display_build: Build) -> None:
    builds = EditRecorder(display_build)
    component = BuildEditScreen(
        display_build,
        FakeClient.serving(bot_application(builds=builds, edits=builds.runner)),
        edit_workspace(display_build),
        actor=build_edit_actor,
        authorize=AsyncCallRecorder(result=True),
        render_build=MagicMock(return_value=sl.status("card")),
        refresh_posts=AsyncCallRecorder(),
    )

    async with sd.testing.stage(component) as ui:
        await ui.press("close")
        assert await component.wait() == sd.Cancelled(sd.ScreenCancelReason.USER)
        assert ui.root.finished

    assert builds.runner.commands == []
    assert not component.saved


async def test_build_editor_turns_a_revision_conflict_into_a_reload_choice(
    display_build: Build, monkeypatch: pytest.MonkeyPatch
) -> None:
    builds = EditRecorder(display_build, conflict=True)
    workspace = edit_workspace(display_build)
    assert workspace.prefill({"description": "Revised build description"}) is None
    component = BuildEditScreen(
        display_build,
        FakeClient.serving(bot_application(builds=builds, edits=builds.runner)),
        workspace,
        actor=build_edit_actor,
        authorize=AsyncCallRecorder(result=True),
        render_build=MagicMock(return_value=None),
        refresh_posts=AsyncCallRecorder(),
    )

    async with sd.testing.stage(component) as ui:
        await ui.press("review")
        await ui.press("apply")

        assert component.saved is False
        assert component.conflict
        assert "changed while you were editing" in str(component.render())
        assert "Reload latest" in str(component.render())
        assert component.outcome is None
        assert not ui.root.finished


def test_build_card_isolates_submitter_markdown(display_build: Build) -> None:
    description = ">>> Uses *two* observers\n\nSecond paragraph with an unmatched **"
    build = replace(display_build, description=description, miscellaneous_restrictions=["Locational With Fixes"])

    payload = render_payload([build_card_module.build_card(build)]).layout.to_components()
    contents = [child["content"] for child in payload[0]["components"] if "content" in child]
    assert any("*two*" in content and r"unmatched \*\*" in content for content in contents)
    assert "**Locational** with known fixes for each location." in contents
    assert any(content.endswith("Submission ID: 7") for content in contents)


def test_search_results_use_named_selection_and_direct_build_action() -> None:
    record = RecordSearchHit(
        "record-1",
        catalogue_name("Smallest 2x2 door"),
        7,
        "Observerless 2x2 Door",
        RecordCriterion.SMALLEST,
    )
    page = SearchPage(
        (record, BuildSearchHit("8", catalogue_name("Fast door"), "confirmed")),
        total=1,
        next=None,
        prev=None,
    )
    view = SearchScreen(FakeClient.serving(bot_application(search=SearchRecorder())), SearchRequest("door"), page)

    bot = make_layout_bot()
    message_root = bot.ui.mount(view, access=sd.Owner(123), timeout=180)
    rendered = commit_render(message_root)
    result_select = sd.testing.query(rendered, select(discord.ui.Select)).all()[0].node
    assert [option.label for option in result_select.options] == ["Smallest 2x2 door", "Fast door"]
    assert "Close" not in str(rendered.to_components())


class SchematicSummaryReader:
    def __init__(self, summary: BuildSchematicSummary | None, *, fail: bool = False) -> None:
        self.summary = summary
        self.fail = fail
        self.calls: list[int] = []

    async def summary_for(self, build_id: int) -> BuildSchematicSummary | None:
        self.calls.append(build_id)
        if self.fail:
            raise OSError("database unavailable")
        return self.summary


def card_schematic(*, multiple: bool = False) -> BuildSchematicSummary:
    return BuildSchematicSummary(
        width=12,
        height=8,
        length=10,
        schematic_id=42,
        download_url="https://api.example.com/v1/builds/7/schematics/42/content",
        filename="door [copy].litematic",
        multiple_files=multiple,
    )


@pytest.mark.parametrize("status", [BuildStatus.PENDING, BuildStatus.REJECTED])
@pytest.mark.usefixtures("discord_screen_context")
async def test_build_card_does_not_fetch_public_download_for_unpublished_build(
    display_build: Build, status: BuildStatus
) -> None:
    display_build.submission_status = status
    reader = SchematicSummaryReader(card_schematic())
    await render_build_card(display_build, MediaPreviewClient(), schematic_summaries=reader)
    assert reader.calls == []
