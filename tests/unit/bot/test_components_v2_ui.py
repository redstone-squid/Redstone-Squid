"""Structural tests for the bot's semantic Components V2 workflows."""

from dataclasses import replace
from typing import cast, override
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import discord
import pytest

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.catalogue.search.results import SearchScreen
from squid.bot.routes import ScreenUnavailable
from squid.bot.submission import build_card as build_card_module
from squid.bot.submission.build_card import BuildCard, build_metadata_fields, render_build_card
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
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.builds.models import Build, BuildLink, Door
from squid.core.edits.domain import Revision, RevisionConflictError
from squid.core.media.application.build_media import PublishedBuildMedia, PublishedMediaItem
from squid.core.messages.domain import MessageRef, MessageSnapshot
from squid.core.records.domain import RecordCriterion
from squid.core.search.application import SearchService
from squid.core.search.application.fields import FieldRegistry
from squid.core.search.application.results import BuildSearchHit, RecordSearchHit, SearchPage
from squid.core.search.domain import SearchRequest
from squid.core.sponsors import PublicSponsor
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition
from squid_i18n import source_text
from squid_ui.ext.discord import SessionSpec
from squid_ui.ext.discord.delivery import DeliveryResult
from squid_ui.ext.discord.limits import Axis
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import (
    AsyncCallRecorder,
    assert_within_limits,
    commit_render,
    delivered_to,
    interaction_harness,
    message_harness,
)
from squid_ui.planning.resources import ResourceCost
from squid_ui.selectors import index_tree, query, scope, select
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


class BuildRecorder(BuildService):
    def __init__(self) -> None:
        pass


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


@pytest.mark.parametrize("draft", [False, True])
def test_build_card_hides_source_content_behind_preview(draft: bool) -> None:
    content = "Original **source** " + "x" * 400
    if draft:
        build = Door(source_messages=(MessageSnapshot(id=3, guild_id=1, channel_id=2, content=content),))
    else:
        build = Door(
            id=7,
            source_messages=(MessageRef(id=3, guild_id=1, channel_id=2),),
            source_message_content=content,
        )

    payload = render_payload([build_card_module.build_card(build)]).layout.to_components()

    source_row = next(
        child for child in payload[0]["components"] if child["type"] == discord.ComponentType.action_row.value
    )
    preview, jump = source_row["components"]
    assert preview["custom_id"] == preview_build_source.custom_id(channel_id=2, message_id=3)
    assert jump["url"] == "https://discord.com/channels/1/2/3"
    assert "Original **source**" not in str(payload)
    assert "x" * 100 not in str(payload)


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


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/build.png?signature=abc",
        "https://example.com/build.webp#preview",
    ],
)
async def test_build_card_preserves_image_urls(display_build: Build, url: str) -> None:
    display_build.links = [BuildLink(url=url, media_type="image")]

    payload = render_payload([await render_build_card(display_build, MediaPreviewClient())]).layout.to_components()

    assert url in str(payload)


@pytest.mark.parametrize(
    ("status", "prefix"),
    [(BuildStatus.PENDING, "Pending: "), (BuildStatus.REJECTED, "Rejected: "), (BuildStatus.APPROVED, "")],
)
async def test_build_card_keeps_review_markers_on_the_heading(
    display_build: Build, status: BuildStatus, prefix: str
) -> None:
    display_build.submission_status = status
    display_build.ai_generated = True
    card = await render_build_card(display_build, MediaPreviewClient())
    content = str(render_payload([card]).layout.to_components())
    assert f"{prefix}{display_build.catalogue_name.formal.first_line} 🤖" in content
    assert "Observerless" in content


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


async def test_build_card_does_not_embed_unresolved_page_urls(display_build: Build) -> None:
    url = "https://example.com/album/123"
    display_build.links = [BuildLink(url=url, media_type="image")]

    thumbnail, media = await build_card_module._get_media_urls(display_build, MediaPreviewClient())
    payload = render_payload([await render_build_card(display_build, MediaPreviewClient())])

    assert thumbnail is None
    assert media == []
    assert url in str(payload.layout.to_components())


async def test_build_card_resolves_imgur_album_image_and_video(display_build: Build) -> None:
    url = "https://imgur.com/a/SYA1OuC"
    image = "https://i.imgur.com/YQ2b2aO.jpg?fbplay"
    video = "https://i.imgur.com/YQ2b2aO.mp4"
    display_build.links = [BuildLink(url=url, media_type="image")]
    previews = AsyncMock(spec=MediaPreviewClient)
    previews.get.return_value = {"image": image, "video": video}

    payload = render_payload([await render_build_card(display_build, previews)])
    components = list(payload.layout.walk_children())

    assert [item.media.url for item in components if isinstance(item, discord.ui.Thumbnail)] == [image]
    assert [
        entry.media.url for item in components if isinstance(item, discord.ui.MediaGallery) for entry in item.items
    ] == [video]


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


async def test_build_card_keeps_remaining_images_and_videos(display_build: Build) -> None:
    images = [f"https://example.com/image-{index}.png" for index in range(12)]
    video = "https://example.com/demo.mp4?signature=abc"
    video_page = "https://example.com/watch/123"
    display_build.links = [
        *(BuildLink(url=url, media_type="image") for url in images),
        BuildLink(url=video, media_type="video"),
        BuildLink(url=video_page, media_type="video"),
    ]

    thumbnail, media = await build_card_module._get_media_urls(display_build, MediaPreviewClient())
    payload = render_payload([await render_build_card(display_build, MediaPreviewClient())]).layout.to_components()

    assert thumbnail == images[0]
    assert media == [*images[1:], video]
    for url in (*images, video, video_page):
        assert url in str(payload)


async def test_build_card_video_without_preview_stays_in_gallery(display_build: Build) -> None:
    video = "https://example.com/demo.webm"
    display_build.links = [BuildLink(url=video, media_type="video")]

    thumbnail, media = await build_card_module._get_media_urls(display_build, MediaPreviewClient())

    assert thumbnail is None
    assert media == [video]


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (BuildStatus.PENDING, sl.Role("build.pending", sl.Tone.WARNING, marker="⏳ ")),
        (BuildStatus.APPROVED, sl.Role("build.approved", sl.Tone.SUCCESS)),
        (BuildStatus.REJECTED, sl.Role("build.rejected", sl.Tone.DANGER)),
    ],
)
def test_build_statuses_have_domain_roles(status: BuildStatus, expected: sl.Role) -> None:
    assert build_card_module._status_tone(status, build_id=7) == expected


@pytest.mark.parametrize("status", [None, cast(BuildStatus, "legacy")])
def test_missing_or_unknown_build_status_is_neutral_and_reported(
    status: BuildStatus | None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    metrics: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(
        build_card_module,
        "add_counter",
        lambda name, *, attributes: metrics.append((name, attributes)),
    )

    colour = build_card_module._status_tone(status, build_id=7)

    assert colour is sl.Tone.NEUTRAL
    assert metrics == [
        (
            "squid.build.invalid_submission_status",
            {"squid.build.status": "None" if status is None else "legacy"},
        )
    ]
    assert "Build 7 has no valid submission status" in caplog.text


async def test_build_editor_shows_the_edit_form_sections(display_build: Build) -> None:
    component = BuildEditScreen(
        display_build,
        FakeClient.serving(bot_application(builds=BuildRecorder(), edits=BuildEditRecorder())),
        edit_workspace(display_build),
        actor=build_edit_actor,
        authorize=AsyncCallRecorder(result=True),
        render_build=MagicMock(return_value=None),
        refresh_posts=AsyncCallRecorder(),
    )

    # `projection` is an atomic resource, so reading its status aborts a discovery render
    # until it has settled. A mount settles it before rendering; calling `render()` straight
    # from a test has to do the same. The loader returns the seed the constructor supplied,
    # so this touches no service.
    await component.projection.reload()

    rendered = str(component.render())
    assert "Observerless" in rendered
    assert "Not in the catalogue" not in rendered
    assert "Open new editor" not in str(component.render())
    assert "build-edit-recovery" not in str(component.render())
    assert component._current()[0] is display_build


def test_build_editor_declares_keyed_topic_following_policy() -> None:
    assert isinstance(BuildEditScreen.__response_spec__.session, SessionSpec)
    assert BuildEditScreen.__response_spec__.session.name == "build-edit"
    assert BuildEditScreen.__response_spec__.timeout == 900
    assert BuildEditScreen.__response_spec__.live_updates is True
    assert BuildEditScreen.__response_spec__.retain_routed_on_timeout is True


async def test_expired_build_editor_retains_only_the_fresh_recovery_route(display_build: Build) -> None:
    component = BuildEditScreen(
        display_build,
        FakeClient.serving(bot_application(builds=BuildRecorder(), edits=BuildEditRecorder())),
        edit_workspace(display_build),
        actor=build_edit_actor,
        authorize=AsyncCallRecorder(result=True),
        render_build=MagicMock(return_value=sl.status("card")),
        refresh_posts=AsyncCallRecorder(),
    )
    bot = make_layout_bot()
    interaction = interaction_harness(user_id=7)
    interaction.client = bot
    result = await (await sd.request(interaction)).respond(component)
    assert isinstance(result, sd.Presented)
    message_root = result.root
    assert message_root.retain_routed_on_timeout is True
    assert not component.expired
    active = interaction.response.send_message.await_args.kwargs["view"]
    assert not sd.testing.query(active, 'Button[label="Open new editor"]').exists()

    await message_root.handle_timeout()

    assert component.expired
    expired = interaction.edit_original_response.await_args.kwargs["view"]
    buttons = {
        match.node.label: match.node.disabled for match in sd.testing.query(expired, select(discord.ui.Button)).all()
    }
    assert buttons == {"Open new editor": False}
    assert sd.testing.query(expired, 'TextDisplay[text*="Unsaved changes were discarded"]').exists()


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


def test_build_card_escapes_inline_title_and_fits_a_long_description(display_build: Build) -> None:
    build = replace(
        display_build,
        extra_info={"unknown_restrictions": {"component_restrictions": ["*Custom*\nrestriction"]}},
        description="Uses *two* observers. " + "x" * 510 + " End of description.",
    )

    available = 512
    reservation = ResourceCost({Axis.DISPLAY_TEXT: sd.limits.LIMITS.total_text - available})
    presentation = render_payload([build_card_module.build_card(build)], reservation=reservation)
    payload = str(presentation.layout.to_components())
    assert repr(r"\*Custom\* restriction")[1:-1] in payload
    assert "Uses *two* observers." in payload
    assert "End of description." not in payload
    assert_within_limits(presentation.layout, limits=replace(sd.limits.LIMITS, total_text=available))


def test_build_card_credits_the_sponsoring_server_and_website(display_build: Build) -> None:
    build = replace(
        display_build,
        sponsor=PublicSponsor(
            UUID("00000000-0000-4000-8000-000000000801"),
            display_name="Sponsor Network",
            address="play.example.test",
            website_url="https://example.test/",
        ),
    )

    metadata = build_metadata_fields(build)

    assert metadata["Sponsoring Server"] == "Sponsor Network"
    assert metadata["Sponsor Website"] == "https://example.test/"


def test_build_card_shows_declared_editions_and_bounds_before_the_catalogue_is_loaded(display_build: Build) -> None:
    display_build.compatibility = BuildCompatibility(
        (
            EditionClaims("Java", (ReleaseClaim("from", "1.20.4"),)),
            EditionClaims("Bedrock"),
        )
    )
    assert build_metadata_fields(display_build)["Versions"].splitlines() == [
        "Java · 1.20.4+",
        "Bedrock · Release unknown",
    ]


def test_build_card_shows_reported_estimate_as_volume_when_dimensions_are_missing(display_build: Build) -> None:
    display_build.dimensions = (None, None, None)
    display_build.reported_volume = 96
    display_build.reported_volume_approximate = True

    metadata = build_metadata_fields(display_build)

    assert metadata["Volume"] == "≈96"
    assert "Reported volume" not in metadata
    assert "Build dimensions" not in metadata


def test_build_card_explains_the_discrepancy_between_exact_volumes(display_build: Build) -> None:
    display_build.dimensions = (4, 5, 6)
    display_build.reported_volume = 96

    metadata = build_metadata_fields(display_build)

    assert metadata["Volume"] == "120"
    assert metadata["⚠ Volume discrepancy"] == "Dimensions imply 120 blocks. Submitted volume is 96 blocks."


@pytest.mark.parametrize(
    ("closing", "expected"),
    [(14, ("14 gt", "14 gt")), (61, ("0.7 s", "3.05 s"))],
)
def test_build_card_timings_share_one_unit(display_build: Build, closing: int, expected: tuple[str, str]) -> None:
    """A timing over three seconds switches the whole card to seconds, keeping opening and closing comparable."""
    assert isinstance(display_build, Door)
    display_build.normal_opening_time = 14
    display_build.normal_closing_time = closing

    metadata = build_metadata_fields(display_build)

    assert (metadata["Opening Time"], metadata["Closing Time"]) == expected


def test_build_card_lists_approved_showcase_tags(display_build: Build) -> None:
    def tag(key: str, kind: TagSemanticKind, *, withdrawn: bool = False) -> TagAssignment:
        definition = TagDefinition(
            stable_key=key,
            display_name=key.title(),
            authority=TagAuthority.USER if kind is TagSemanticKind.SHOWCASE else TagAuthority.OFFICIAL,
            semantic_kind=kind,
            value_type=TagValueType.NONE,
            moderation_status=TagModerationStatus.APPROVED,
            withdrawn=withdrawn,
        )
        return TagAssignment(definition)

    display_build.tags = [
        tag("compact", TagSemanticKind.SHOWCASE),
        tag("retired", TagSemanticKind.SHOWCASE, withdrawn=True),
        tag("seamless", TagSemanticKind.PATTERN),
        tag("silent", TagSemanticKind.SHOWCASE),
    ]

    assert build_metadata_fields(display_build)["Tags"] == "Compact, Silent"


async def test_build_card_renders_bounded_human_attachment_evidence(display_build: Build) -> None:
    display_build.extra_info["schematic_duplicates"] = [
        {
            "build_id": 7,
            "title": "2x2 Seamless Door",
            "tier": "identical",
            "footprint_distance": 0.0,
            "source_attachments": [
                {"attachment_id": "a", "filename": "alternate.litematic"},
                {"attachment_id": "b", "filename": "second.litematic"},
                {"attachment_id": "c", "filename": "third.litematic"},
                {"attachment_id": "d", "filename": "fourth.litematic"},
            ],
        }
        for _ in range(8)
    ]
    display_build.extra_info["attachment_failures"] = [
        {
            "attachment_id": str(index),
            "filename": f"broken-{index}.litematic",
            "stage": "analysis",
            "detail": "bad\nnews " + "x" * 2_000,
        }
        for index in range(8)
    ]
    build = display_build

    metadata = build_metadata_fields(build)
    presentation = render_payload([await render_build_card(build, MediaPreviewClient())])

    duplicate = metadata["⚠ Possible duplicate"]
    failure = metadata["⚠ Attachment issues"]
    assert "2x2 Seamless Door (#7)" in duplicate
    assert "alternate.litematic" in duplicate
    assert "and 2 more" in duplicate
    assert "…and 3 more" in duplicate
    assert "broken-0.litematic — bad news" in failure
    assert "…and 4 more" in failure
    assert len(duplicate) <= 1_000
    assert len(failure) <= 1_000
    assert "Attachment issues" in str(presentation.layout.to_components())
    assert_within_limits(presentation.layout)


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


def test_search_results_preserve_page_warnings_without_refetching_the_initial_page() -> None:
    service = SearchRecorder()
    page = SearchPage(
        (BuildSearchHit("8", catalogue_name("Fast door"), "confirmed"),),
        total=1,
        next=None,
        prev=None,
        warnings=("Semantic fallback used",),
    )
    view = SearchScreen(FakeClient.serving(bot_application(search=service)), SearchRequest("door"), page)

    bot = make_layout_bot()
    payload = commit_render(bot.ui.mount(view, access=sd.Owner(123), timeout=180)).to_components()

    assert service.calls == []
    assert "Semantic fallback used" in str(payload)


@pytest.mark.asyncio
async def test_search_timeout_disables_bound_controls() -> None:
    page = SearchPage((BuildSearchHit("8", catalogue_name("Fast door"), "confirmed"),), total=1, next=None, prev=None)
    view = SearchScreen(FakeClient.serving(bot_application(search=SearchRecorder())), SearchRequest("door"), page)
    bot = make_layout_bot()
    message_root = bot.ui.mount(view, access=sd.Owner(123), timeout=180)
    message = message_harness()
    await message_root.send(delivered_to(message))

    await message_root.finish()

    message.edit.assert_awaited_once()
    disabled = message.edit.await_args.kwargs["view"]
    controls = sd.testing.query(disabled, select(discord.ui.Button).union(select(discord.ui.Select))).all()
    assert controls
    assert all(control.node.disabled for control in controls)


async def test_build_history_survives_a_failed_card_refresh(display_build: Build) -> None:
    builds = EditRecorder(display_build)
    before = display_build.description
    workspace = edit_workspace(display_build)
    assert workspace.prefill({"description": "Revised build description"}) is None

    def unavailable_card(build: Build) -> sl.LayoutNode[ComponentsV2Target, sd.Request]:
        raise RuntimeError("card service unavailable")

    component = BuildEditScreen(
        display_build,
        FakeClient.serving(bot_application(builds=builds, edits=builds.runner)),
        workspace,
        actor=build_edit_actor,
        authorize=AsyncCallRecorder(result=True),
        render_build=unavailable_card,
        refresh_posts=AsyncCallRecorder(),
    )
    async with sd.testing.stage(component) as ui:
        await ui.press("review")
        await ui.press("apply")
        assert component.saved
        assert component.controller.refresh_failed
        assert component.controller.undoable
        assert builds.runner.build.description == "Revised build description"
        assert await component.controller.undo() is not None
        assert builds.runner.build.description == before
        assert component.controller.redoable
        # A change outside this session invalidates redo even if its field is unchanged.
        builds.runner.build.display_name = "someone else's change"
        builds.runner.build.revision += 1
        with pytest.raises(RevisionConflictError):
            await component.controller.redo()
        assert builds.runner.build.display_name == "someone else's change"
        assert builds.runner.build.description == before


async def test_build_pending_colour_can_change_without_changing_other_warnings(display_build: Build) -> None:
    card = await render_build_card(display_build, MediaPreviewClient())
    layout = sl.themed(
        sl.Palette(warning=0x654321, roles={"build.pending": 0x123456}),
        card,
        sl.section("General warning", accent=sl.Tone.WARNING),
    )
    payload = render_payload([layout]).layout.to_components()
    assert [item["accent_color"] for item in payload] == [0x123456, 0x654321]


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


@pytest.mark.parametrize("multiple", [False, True])
@pytest.mark.usefixtures("discord_screen_context")
async def test_build_card_shows_compact_attachment_specific_dimensions(display_build: Build, multiple: bool) -> None:
    display_build.submission_status = BuildStatus.APPROVED
    reader = SchematicSummaryReader(card_schematic(multiple=multiple))
    node = await render_build_card(display_build, MediaPreviewClient(), schematic_summaries=reader)
    presentation = render_payload([node])
    payload = str(presentation.layout.to_components())
    assert "12 \u00d7 8 \u00d7 10 blocks" in payload
    assert "/v1/builds/7/schematics/42/content" in payload
    assert ("door" if multiple else "Download schematic") in payload
    assert "palette" not in payload.lower()
    assert "verified" not in payload.lower()
    assert reader.calls == [7]
    assert isinstance(node, sl.semantic.Section)
    # The shorter resource entry retains the exact download, with no dimensions.
    tree = index_tree(node)
    schematic_entry = select(sl.semantic.Field).where(
        lambda field: "/schematics/42/content" in source_text(field.value)
    )
    resource_fields = select(sl.semantic.Fields).has(schematic_entry, direct=True)
    resource_section = select(sl.semantic.Section).has(resource_fields, direct=True)
    resource = query(tree, select(node).children(resource_section)).one()
    entries = query(tree, scope().children(select(sl.semantic.Fields)), within=resource).one().node
    measured = entries.fields[0]
    assert "/schematics/42/content" in source_text(measured.fallbacks[0])
    assert "12 \u00d7 8 \u00d7 10" not in source_text(measured.fallbacks[0])


@pytest.mark.parametrize("status", [BuildStatus.PENDING, BuildStatus.REJECTED])
@pytest.mark.usefixtures("discord_screen_context")
async def test_build_card_does_not_fetch_public_download_for_unpublished_build(
    display_build: Build, status: BuildStatus
) -> None:
    display_build.submission_status = status
    reader = SchematicSummaryReader(card_schematic())
    await render_build_card(display_build, MediaPreviewClient(), schematic_summaries=reader)
    assert reader.calls == []


@pytest.mark.parametrize("fail", [False, True])
@pytest.mark.usefixtures("discord_screen_context")
async def test_missing_schematic_summary_keeps_the_ordinary_card(display_build: Build, fail: bool) -> None:
    display_build.submission_status = BuildStatus.APPROVED
    reader = SchematicSummaryReader(None, fail=fail)
    payload = render_payload([await render_build_card(display_build, MediaPreviewClient(), schematic_summaries=reader)])
    content = str(payload.layout.to_components())
    assert "Submission ID: 7" in content
    assert "Download schematic" not in content
    assert "database unavailable" not in content


@pytest.mark.usefixtures("discord_screen_context")
async def test_unsaved_build_skips_schematic_lookup(display_build: Build) -> None:
    display_build = Door(submission_status=BuildStatus.APPROVED)
    display_build.submission_status = BuildStatus.APPROVED
    reader = SchematicSummaryReader(card_schematic())
    await render_build_card(display_build, MediaPreviewClient(), schematic_summaries=reader)
    assert reader.calls == []
