"""Public catalogue API contract extensions."""

from dataclasses import replace
from datetime import datetime
from typing import Any, override
from uuid import UUID

import pytest

from squid.api.security import ANONYMOUS
from squid.api.v1.records import get_record
from squid.api.v1.schemas.builds import BuildDetail, DoorDetails, ExtenderDetails, GeneralDetails
from squid.core.builds.application import PublicBuildLinks, PublicBuildPreview, PublicBuildSummary
from squid.core.builds.domain import BuildStatus, MediaTypeLiteral
from squid.core.builds.models import Build, Door, Extender, Utility
from squid.core.messages.domain.models import MessageRef
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.read_models import PublicRecordDetail
from squid.core.records.application.standings import StandingHolder, StandingOutcome, TitleStanding
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.build_records import BuildRecords
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.sponsors import PublicSponsor
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition
from tests.support.catalogue import catalogue_name
from tests.support.tags import assign_tags, official_tag
from tests.unit.api.fakes import MockBuildQueries, build_application


def catalogue_build(build_id: int, **changes: Any) -> Build:
    values: dict[str, Any] = {
        "id": build_id,
        "submitter_account_id": 123,
        "submission_status": BuildStatus.APPROVED,
        "versions": ["Java 1.21.5"],
        "version_spec": ">=1.21",
        "width": 3,
        "height": 4,
        "depth": 5,
        "door_width": 2,
        "door_height": 3,
        "patterns": ["Regular"],
        "orientation": "Door",
        "normal_opening_time": 8,
        "normal_closing_time": 10,
    }
    url_fields = {name: changes.pop(name) for name in ("image_urls", "video_urls", "render_urls") if name in changes}
    values.update(changes)
    build = Door(**values)
    media_types: dict[str, MediaTypeLiteral] = {
        "image_urls": "image",
        "video_urls": "video",
        "render_urls": "render",
    }
    for name, urls in url_fields.items():
        build.replace_links(media_types[name], urls)
    return build


def published_record(*holder_build_ids: int) -> TitleStanding:
    return TitleStanding(
        2222,
        None,
        1,
        CategoryIdentity(DoorShape("2x3", "Door")),
        RecordCriterion.FASTEST,
        StandingOutcome(tuple(StandingHolder(id_, {}) for id_ in holder_build_ids)),
        catalogue_name=catalogue_name("Fastest 2x3 door", "All versions"),
    )


class HolderQueries(MockBuildQueries):
    def __init__(self, *builds: Build) -> None:
        self.builds = {build.id: build for build in builds}

    @override
    async def get(self, build_id: int) -> Build | None:
        return self.builds.get(build_id)

    @override
    async def get_public_links(self, build_id: int) -> PublicBuildLinks:
        return PublicBuildLinks(build_id, tuple(self.builds[build_id].links))


class PublicRecordFake(PublicRecordQueryService):
    def __init__(self, record: TitleStanding, builds: list[Build]) -> None:
        self.record = record
        self.builds = tuple(PublicBuildSummary.from_build(build) for build in builds)
        self.requests: list[int] = []

    @override
    async def get(
        self,
        record_id: int,
        *,
        version: str = "all_time",
        at: datetime | None = None,
        as_published_at: datetime | None = None,
    ) -> PublicRecordDetail | None:
        self.requests.append(record_id)
        if record_id != self.record.title_id:
            return None
        return PublicRecordDetail.from_standing(self.record, {build.id: build for build in self.builds})


def test_build_summary_exposes_catalogue_card_fields_and_stable_tag_keys() -> None:
    definition = TagDefinition(
        id=4,
        stable_key="official_seamless",
        display_name="Seamless",
        authority=TagAuthority.OFFICIAL,
        semantic_kind=TagSemanticKind.RESTRICTION,
        value_type=TagValueType.NONE,
        moderation_status=TagModerationStatus.APPROVED,
    )
    build = catalogue_build(
        42,
        display_name="Vault prototype",
        ai_generated=True,
        tags=[TagAssignment(definition)],
        render_urls=["http://unsafe.example/render.png", "https://media.example/render.png"],
        image_urls=["https://media.example/submitted.png"],
    )

    summary = PublicBuildSummary.from_build(build)

    assert summary.details_need_verification
    assert summary.given_name == "Vault prototype"
    assert summary.preview == PublicBuildPreview(kind="render", url="https://media.example/render.png")
    assert summary.version_spec == ">=1.21"
    assert summary.versions == ("Java 1.21.5",)
    assert summary.opening_time == 8
    assert summary.closing_time == 10
    assert summary.tags[0].key == "official_seamless"


def test_public_build_shows_only_its_most_specific_restriction() -> None:
    build = catalogue_build(42)
    assign_tags(build, *(official_tag(name, "wiring-placement") for name in ("Full Seamless", "Quart Seamless")))
    detail = BuildDetail.from_domain(build, BuildRecords())
    listing = PublicBuildSummary.from_build(build, include_broader_tags=True)
    assert [tag.name for tag in listing.tags] == ["Full Seamless", "Quart Seamless"]
    assert [tag.name for tag in detail.tags] == ["Full Seamless"]
    assert detail.restrictions["wiring_placement_restrictions"] == ["Full Seamless"]
    assert "Full Seamless" in detail.catalogue_name.inline
    assert "Quart Seamless" not in detail.catalogue_name.inline


def test_build_detail_lists_names_that_match_no_official_tag() -> None:
    build = catalogue_build(42)
    build.extra_info = {
        "unknown_restrictions": {"component_restrictions": ["Glassless"]},
        "unknown_patterns": ["Spiral"],
        "unknown_showcase_tags": ["Speedrun"],
    }

    assert BuildDetail.from_domain(build, BuildRecords()).unofficial_tags == ("Glassless", "Spiral", "Speedrun")


@pytest.mark.parametrize(
    ("renders", "images", "expected"),
    [
        (["not a URL"], ["https://media.example/image.png"], ("image", "https://media.example/image.png")),
        (["http://media.example/render.png"], ["http://media.example/image.png"], None),
        ([], [], None),
    ],
)
def test_build_summary_uses_only_valid_https_previews(
    renders: list[str],
    images: list[str],
    expected: tuple[str, str] | None,
) -> None:
    build = catalogue_build(42, render_urls=renders, image_urls=images)
    preview = PublicBuildSummary.from_build(build).preview

    assert ((preview.kind, preview.url) if preview is not None else None) == expected


def test_approved_cards_prefer_retained_images_to_external_pages() -> None:
    build = catalogue_build(42, image_urls=["https://imgur.com/album"])
    hosted = PublicBuildPreview("image", "https://api.example/v1/builds/42/media/upload/content", 640, 480)
    build.retained_preview = hosted
    assert PublicBuildSummary.from_build(build).preview == hosted
    build.submission_status = BuildStatus.PENDING
    assert PublicBuildSummary.from_build(build).preview != hosted


def test_video_only_builds_are_previewed_by_a_still_after_any_image() -> None:
    build = catalogue_build(42, video_urls=["https://youtu.be/8j1c4iGM3yI", "https://example.org/clip.mp4"])
    still = "https://i.ytimg.com/vi/8j1c4iGM3yI/hqdefault.jpg"
    assert PublicBuildSummary.from_build(build).preview == PublicBuildPreview("video", still, thumbnail_url=still)

    upload = "https://api.example/v1/builds/42/media/upload/thumbnail"
    build.retained_preview = PublicBuildPreview("video", f"{upload}?size=medium", 1280, 720, upload)
    assert PublicBuildSummary.from_build(build).preview == build.retained_preview

    build.add_link("image", "https://media.example/image.png")
    preview = PublicBuildSummary.from_build(build).preview
    assert preview is not None
    assert preview.kind == "image"


def test_build_detail_inherits_card_fields_without_duplicate_constructor_values() -> None:
    detail = BuildDetail.from_domain(
        catalogue_build(
            42,
            render_urls=["https://media.example/render.png"],
            description="A compact door.",
        ),
        BuildRecords(),
    )

    assert detail.preview is not None
    assert detail.versions == ("Java 1.21.5",)
    assert detail.opening_time == 8
    assert detail.description == "A compact door."


def test_build_detail_exposes_only_the_immutable_public_sponsor_projection() -> None:
    installation_id = UUID("33333333-3333-4333-8333-333333333333")
    detail = BuildDetail.from_domain(
        catalogue_build(
            42,
            sponsor=PublicSponsor(
                installation_id,
                display_name="Example server",
                address="play.example.test",
                description="A public profile",
                website_url="https://example.test/server",
            ),
        ),
        BuildRecords(),
    )

    assert detail.sponsor is not None
    assert detail.sponsor.model_dump(mode="json") == {
        "installation_id": str(installation_id),
        "display_name": "Example server",
        "address": "play.example.test",
        "description": "A public profile",
        "website_url": "https://example.test/server",
    }


@pytest.mark.asyncio
async def test_record_detail_hydrates_holders_in_record_order() -> None:
    record = published_record(41, 42)
    records = PublicRecordFake(record, [catalogue_build(41), catalogue_build(42)])

    detail = await get_record.fn(record.title_id, records, build_application(), ANONYMOUS)

    assert detail.holder_build_ids == (41, 42)
    assert [build.id for build in detail.holder_builds] == [41, 42]
    assert records.requests == [record.title_id]


@pytest.mark.asyncio
async def test_record_detail_carries_the_gallery_of_a_sole_holder_only() -> None:
    images = ["https://media.example/one.png", "https://media.example/two.png"]
    sole, first, second = (catalogue_build(id, image_urls=images) for id in (41, 42, 43))
    application = replace(build_application(), build_queries=HolderQueries(sole, first, second))

    alone = await get_record.fn(2222, PublicRecordFake(published_record(41), [sole]), application, ANONYMOUS)
    shared = await get_record.fn(
        2222, PublicRecordFake(published_record(42, 43), [first, second]), application, ANONYMOUS
    )

    assert [media.url for media in alone.holder_media] == images
    assert shared.holder_media == ()


def test_build_detail_links_the_first_source_message_posted_in_a_server() -> None:
    build = catalogue_build(
        42,
        source_messages=(MessageRef(1, channel_id=10), MessageRef(2, channel_id=20, guild_id=200)),
    )

    assert (
        BuildDetail.from_domain(build, BuildRecords()).original_message_url == "https://discord.com/channels/200/20/2"
    )
    assert BuildDetail.from_domain(catalogue_build(43), BuildRecords()).original_message_url is None


def test_detail_details_are_keyed_by_the_build_category() -> None:
    """Category-specific facts arrive under a member matching the category."""
    door = BuildDetail.from_domain(catalogue_build(1), BuildRecords())
    assert isinstance(door.details, DoorDetails)
    assert door.details.category == "Door"
    assert door.details.door_dimensions.width == 2
    assert door.details.orientation == "Door"
    assert door.details.patterns == ["Regular"]

    extender = BuildDetail.from_domain(
        Extender(
            id=2,
            submitter_account_id=1,
            submission_status=BuildStatus.APPROVED,
            orientation="Upward",
            extension_length=6,
        ),
        BuildRecords(),
    )
    assert isinstance(extender.details, ExtenderDetails)
    assert extender.details.category == "Extender"
    assert extender.details.extension_length == 6

    utility = BuildDetail.from_domain(
        Utility(id=3, submitter_account_id=1, submission_status=BuildStatus.APPROVED), BuildRecords()
    )
    assert isinstance(utility.details, GeneralDetails)
    assert utility.details.category == "Utility"
