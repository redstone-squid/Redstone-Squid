"""Build categories, construction from a spec, display titles, and change summaries."""

import pytest

from squid.core.builds.domain import (
    BuildCategory,
    BuildSpec,
    BuildStatus,
    DoorSpec,
    ExtenderSpec,
)
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.models import Build, Door, Entrance, Extender, OtherBuild, Utility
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
    def test_category_is_a_fact_of_the_type(self, sample_build: Door) -> None:
        assert sample_build.category is BuildCategory.DOOR
        assert Extender().category is BuildCategory.EXTENDER


class TestBuildFromSpec:
    """A spec becomes an unsaved build of its category."""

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


def replace_door(build: Door, **changes: object) -> Door:
    """Copy a build for editing and apply the requested overrides."""
    copied = build.copy_for_edit()
    assert isinstance(copied, Door)
    for name, value in changes.items():
        setattr(copied, name, value)
    return copied


def test_spec_json_round_trip_keeps_category_details() -> None:
    door = BuildSpec(category=BuildCategory.DOOR, details=DoorSpec(door_dimensions=(3, 3, 1)))
    undecided_extender = BuildSpec(details=ExtenderSpec())
    assert BuildSpec.from_json(door.to_json()) == door
    assert BuildSpec.from_json(undecided_extender.to_json()) == undecided_extender
