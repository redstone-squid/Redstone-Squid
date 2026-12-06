"""Build categories, construction from a spec, display titles, and change summaries."""

import json
from dataclasses import replace

import pytest

from squid.core.builds.domain import (
    BuildCategory,
    BuildSpec,
    BuildStatus,
    DoorSpec,
    EntranceSpec,
    ExtenderSpec,
    MediaLink,
    UnresolvedTags,
)
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.domain.titles import format_build_category
from squid.core.builds.errors import InvalidBuildError
from squid.core.builds.models import Build, Door, Entrance, Extender, OtherBuild, Utility
from squid.core.errors import InvalidStateError
from tests.support.tags import assign_tags, official_tag


@pytest.fixture
def sample_build() -> Door:
    """Sample Build instance for testing."""
    build = Door(
        id=1,
        submission_status=BuildStatus.PENDING,
        width=5,
        height=6,
        depth=7,
        door_width=2,
        door_height=3,
        door_depth=1,
        orientation="Door",
        credits=name_credits(["testuser"], legacy=True),
        version_spec="1.19+",
        versions=["Java 1.19.0", "Java 1.19.1", "Java 1.19.2", "Java 1.20.0"],
        ai_generated=False,
        extra_info={},
    )
    assign_tags(
        build,
        official_tag("Regular", "pattern"),
        official_tag("1-wide", "wiring-placement"),
        official_tag("No pistons", "component"),
    )
    build.replace_links("image", ["https://example.com/image.png"])
    build.replace_links("video", ["https://example.com/video.mp4"])
    build.replace_links("world-download", ["https://example.com/world.zip"])
    return build


class TestBuildValidation:
    def test_dimensions_property(self, sample_build: Door):
        sample_build.width = 2
        sample_build.height = 3
        sample_build.depth = 1

        assert sample_build.dimensions == (2, 3, 1)

        sample_build.dimensions = (4, 5, 6)
        assert (sample_build.width, sample_build.height, sample_build.depth) == (4, 5, 6)

    def test_door_dimensions_property(self, sample_build: Door):
        sample_build.door_width = 2
        sample_build.door_height = 3
        sample_build.door_depth = 1

        assert sample_build.door_dimensions == (2, 3, 1)

    def test_base_build_cannot_be_instantiated(self) -> None:
        with pytest.raises(InvalidStateError, match="category subclass"):
            Build()

    def test_category_is_a_fact_of_the_type(self, sample_build: Door) -> None:
        assert sample_build.category is BuildCategory.DOOR
        assert Extender().category is BuildCategory.EXTENDER

    def test_link_helpers_round_trip(self, sample_build: Door) -> None:
        assert sample_build.image_urls == ("https://example.com/image.png",)
        sample_build.add_link("image", "https://example.com/second.png")
        sample_build.add_link("image", "https://example.com/second.png")  # duplicate ignored
        assert sample_build.image_urls == ("https://example.com/image.png", "https://example.com/second.png")
        sample_build.replace_links("image", ["https://example.com/only.png"])
        assert sample_build.image_urls == ("https://example.com/only.png",)
        # Other media types are untouched by replace_links.
        assert sample_build.video_urls == ("https://example.com/video.mp4",)


class TestBuildFromSpec:
    """A spec becomes an unsaved build of its category."""

    def test_requires_a_category(self) -> None:
        with pytest.raises(InvalidBuildError, match="category"):
            Build.from_spec(BuildSpec())

    @pytest.mark.parametrize(
        ("category", "expected_type"),
        [
            (BuildCategory.DOOR, Door),
            (BuildCategory.EXTENDER, Extender),
            (BuildCategory.UTILITY, Utility),
            (BuildCategory.ENTRANCE, Entrance),
            (BuildCategory.OTHER, OtherBuild),
        ],
    )
    def test_produces_the_category_subclass(self, category: BuildCategory, expected_type: type[Build]) -> None:
        spec = BuildSpec(dimensions=(3, None, None), credits=tuple(name_credits(["Alice"], legacy=True)))
        build = Build.from_spec(spec.with_category(category))
        assert type(build) is expected_type
        assert build.width == 3
        assert build.creators_ign == ["Alice"]

    def test_copies_category_details_links_and_unresolved_names(self) -> None:
        spec = BuildSpec(
            category=BuildCategory.DOOR,
            links=(MediaLink("https://example.com/a.png", "image"),),
            unresolved=UnresolvedTags(patterns=("Mystery",)),
            details=DoorSpec(orientation="Skydoor", door_dimensions=(3, 3, 1), normal_opening_time=20),
        )
        build = Build.from_spec(spec, extra_info={"source_submission": {"origin": "web"}})
        assert isinstance(build, Door)
        assert (build.orientation, build.door_dimensions, build.normal_opening_time) == ("Skydoor", (3, 3, 1), 20)
        assert build.image_urls == ("https://example.com/a.png",)
        assert build.extra_info == {"source_submission": {"origin": "web"}, "unknown_patterns": ["Mystery"]}

    def test_keeps_unknown_door_values(self) -> None:
        build = Build.from_spec(BuildSpec().with_category(BuildCategory.DOOR))
        assert isinstance(build, Door)
        assert (build.door_width, build.door_height) == (None, None)
        assert build.orientation is None


class TestBuildTitle:
    def test_get_title_basic(self, sample_build: Door):
        sample_build.submission_status = BuildStatus.PENDING
        sample_build.door_width = 2
        sample_build.door_height = 3
        sample_build.door_depth = 1
        sample_build.orientation = "Door"
        sample_build.ai_generated = False
        assert sample_build.catalogue_name.inline == "No pistons 1-wide 2x3 Door"

    def test_inline_name_keeps_unknown_terms(self, sample_build: Door) -> None:
        sample_build.ai_generated = True
        assign_tags(sample_build, official_tag("Symmetrical", "animated"))
        sample_build.extra_info = {
            "unknown_patterns": ["Mystery Shape"],
            "unknown_restrictions": {
                "miscellaneous_restrictions": ["0.3s", "524 Blocks"],
                "component_restrictions": ["Mysteryless"],
                "wiring_placement_restrictions": ["Odd Wiring"],
            },
        }

        assert sample_build.catalogue_name.inline == (
            "Mysteryless No pistons 1-wide Odd Wiring Symmetrical 2x3 Mystery Shape Door"
        )

    def test_extender_display_title(self) -> None:
        extender = assign_tags(
            Extender(submission_status=BuildStatus.APPROVED, orientation="Upward", extension_length=3),
            official_tag("Regular", "pattern"),
            official_tag("Observerless", "component"),
        )

        assert extender.catalogue_name.inline == "Observerless Upward 3 Piston Extender"

    @pytest.mark.parametrize(
        ("build", "expected"),
        [
            (Utility(submission_status=BuildStatus.PENDING), "Utility"),
            (Entrance(submission_status=BuildStatus.PENDING), "Entrance"),
            (OtherBuild(submission_status=BuildStatus.PENDING), "Other"),
        ],
    )
    def test_generic_category_display_titles(self, build: Build, expected: str) -> None:
        assert build.catalogue_name.inline == expected

    def test_search_display_title_is_plain_and_keeps_canonical_data(self, sample_build: Door) -> None:
        sample_build.versions = ["Java 1.20.0"]
        sample_build.extra_info = {
            "unknown_restrictions": {
                "component_restrictions": ["Mysteryless"],
                "wiring_placement_restrictions": ["Odd Wiring"],
            }
        }

        assign_tags(sample_build, official_tag("Directional", "miscellaneous"))
        formatted = format_build_category(sample_build)

        assert formatted.catalogue_name.formal.first_line == "1-wide Odd Wiring 2x3 Door"
        assert formatted.catalogue_name.formal.second_line == "Mysteryless No pistons Directional"
        assert sample_build.catalogue_name.inline == "Mysteryless No pistons 1-wide Odd Wiring 2x3 Door (Directional)"


class TestBuildDiff:
    """Tests for the change summary the vote session persists."""

    def test_diff_reports_only_real_fields(self, sample_build: Door) -> None:
        other = replace_door(sample_build, door_width=9)
        names = [name for name, _left, _right in sample_build.diff(other)]
        assert names == ["door_width"]
        # Properties are not fields and must not appear as changes.
        assert "dimensions" not in names
        assert "door_dimensions" not in names
        assert "restrictions" not in names
        assert "title" not in names

    def test_diff_renders_links_as_json_safe_url_lists(self, sample_build: Door) -> None:
        """The vote session stores the result in a JSONB column."""
        other = replace_door(sample_build)
        other.replace_links("image", ["https://example.com/new.png"])

        changes = dict((name, (left, right)) for name, left, right in sample_build.diff(other))
        assert "links" not in changes
        assert changes["image_urls"] == (["https://example.com/image.png"], ["https://example.com/new.png"])
        assert json.dumps(sample_build.diff(other))

    def test_diff_rejects_builds_of_different_categories(self, sample_build: Door) -> None:
        with pytest.raises(InvalidBuildError, match="different categories"):
            sample_build.diff(Utility(id=sample_build.id))


def replace_door(build: Door, **changes: object) -> Door:
    """Copy a build for editing and apply the requested overrides."""
    copied = build.copy_for_edit()
    assert isinstance(copied, Door)
    for name, value in changes.items():
        setattr(copied, name, value)
    return copied


def test_spec_category_changes_keep_common_fields_and_reset_incompatible_details() -> None:
    door = DoorSpec(door_dimensions=(3, None, None))
    spec = BuildSpec(dimensions=(9, None, None), details=door)
    assert spec.with_category(BuildCategory.DOOR).details is door
    assert spec.with_category(None).details is door
    extender = spec.with_category(BuildCategory.EXTENDER)
    assert extender.details == ExtenderSpec()
    assert extender.dimensions == (9, None, None)
    assert spec.with_category(BuildCategory.OTHER).details is None


def test_spec_rejects_details_of_another_category() -> None:
    with pytest.raises(InvalidBuildError, match="does not match"):
        BuildSpec(category=BuildCategory.DOOR, details=ExtenderSpec(extension_length=2))
    with pytest.raises(InvalidBuildError, match="does not match"):
        BuildSpec(category=BuildCategory.ENTRANCE, details=DoorSpec())


def test_spec_fills_in_empty_details_and_keeps_shared_ones_across_categories() -> None:
    door = BuildSpec(category=BuildCategory.DOOR)
    assert door.details == DoorSpec()
    opened = replace(door, details=DoorSpec(door_dimensions=(2, 2, 1), orientation="Skydoor"))
    entrance = opened.with_category(BuildCategory.ENTRANCE)
    assert entrance.details == EntranceSpec(door_dimensions=(2, 2, 1))
    assert entrance.with_category(BuildCategory.DOOR).details == DoorSpec(door_dimensions=(2, 2, 1))
    assert BuildSpec.from_json(entrance.to_json()) == entrance


def test_spec_json_round_trip_keeps_category_details() -> None:
    door = BuildSpec(category=BuildCategory.DOOR, details=DoorSpec(door_dimensions=(3, 3, 1)))
    undecided_extender = BuildSpec(details=ExtenderSpec())
    assert BuildSpec.from_json(door.to_json()) == door
    assert BuildSpec.from_json(undecided_extender.to_json()) == undecided_extender
