"""Build edit documents over a saved build's state."""

import pytest

from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.domain import MediaLink
from squid.core.builds.errors import InvalidBuildError
from squid.core.builds.models import Door, Entrance, Extender, Utility
from squid.core.errors import ValidationError


def _edit(build: Door | Entrance | Extender | Utility, changes: dict) -> None:
    build.apply_spec(BuildState.of(build).edited(changes).spec)


def test_omitted_fields_stay_and_supplied_nulls_clear() -> None:
    build = Door(display_name="Original", visible_opening_time=7, visible_closing_time=9)
    _edit(build, {"display_name": "Renamed", "details": {"visible_opening_time": None}})
    assert build.display_name == "Renamed"
    assert (build.visible_opening_time, build.visible_closing_time) == (None, 9)
    _edit(build, {"display_name": None})
    assert (build.display_name, build.visible_closing_time) == (None, 9)


def test_clearing_measurements_clears_their_approximation_flags() -> None:
    build = Door(
        width=4,
        dimensions_approximate=True,
        reported_volume=96,
        reported_volume_approximate=True,
        normal_opening_time=8,
        normal_opening_time_approximate=True,
    )
    _edit(build, {"dimensions": [None, None, None], "reported_volume": None, "details": {"normal_opening_time": None}})

    assert build.dimensions == (None, None, None)
    assert build.reported_volume is None
    assert build.normal_opening_time is None
    assert not build.dimensions_approximate
    assert not build.reported_volume_approximate
    assert not build.normal_opening_time_approximate


def test_unknown_fields_and_category_changes_are_rejected() -> None:
    with pytest.raises(ValidationError):
        BuildState.of(Door()).edited({"extra_user_info": "notes"})
    with pytest.raises(ValidationError):
        BuildState.of(Door()).edited({"category": "Extender"})
    with pytest.raises(InvalidBuildError):
        Door().apply_spec(Extender().spec())


def test_tag_lists_replace_only_their_own_unresolved_names() -> None:
    build = Door(
        extra_info={
            "unknown_restrictions": {
                "component_restrictions": ["New component"],
                "animated_restrictions": ["New motion"],
            },
            "unknown_patterns": ["New pattern"],
        }
    )
    _edit(build, {"component_restrictions": []})
    assert build.extra_info.get("unknown_restrictions") == {"animated_restrictions": ["New motion"]}
    assert build.extra_info.get("unknown_patterns") == ["New pattern"]
    _edit(build, {"patterns": []})
    assert "unknown_patterns" not in build.extra_info
    assert build.extra_info.get("unknown_restrictions") == {"animated_restrictions": ["New motion"]}


def test_links_are_replaced_by_kind_and_keep_untouched_rows() -> None:
    build = Utility()
    build.replace_links("image", ["https://example.com/a.png"])
    build.replace_links("video", ["https://example.com/v.mp4"])
    video = build.links[1]
    _edit(
        build,
        {
            "links": [
                {"url": "https://example.com/b.png", "media_type": "image"},
                {"url": "https://example.com/v.mp4", "media_type": "video"},
            ]
        },
    )
    assert build.image_urls == ("https://example.com/b.png",)
    assert video in build.links
    assert build.spec().links == (
        MediaLink("https://example.com/b.png", "image"),
        MediaLink("https://example.com/v.mp4", "video"),
    )
