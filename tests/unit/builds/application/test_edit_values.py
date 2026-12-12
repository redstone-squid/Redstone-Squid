"""Build edit documents over a saved build's state."""

from dataclasses import fields
from decimal import Decimal

import pytest

from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.domain import MediaLink, ShowcaseTag, UnresolvedTags
from squid.core.builds.domain.expansion import DoorParameterization, ExpansionBranch
from squid.core.builds.errors import InvalidBuildError
from squid.core.builds.models import Door, Entrance, Extender, Utility
from squid.core.errors import ValidationError
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition


def _edit(build: Door | Entrance | Extender | Utility, changes: dict) -> None:
    build.apply_spec(BuildState.of(build).edited(changes).spec)


def test_common_spec_fields_match_the_build_representation() -> None:
    build = Utility()
    spec = build.spec()
    for item in fields(spec):
        if item.name in {"category", "links", "details", "unresolved"}:
            continue
        stored = getattr(build, item.name)
        expected = tuple(stored) if isinstance(stored, list) else stored
        assert getattr(spec, item.name) == expected, item.name


def test_omitted_fields_stay_and_supplied_nulls_clear() -> None:
    build = Door(display_name="Original", visible_opening_time=7, visible_closing_time=9)
    _edit(build, {"display_name": "Renamed", "details": {"visible_opening_time": None}})
    assert build.display_name == "Renamed"
    assert (build.visible_opening_time, build.visible_closing_time) == (None, 9)
    _edit(build, {"display_name": None})
    assert (build.display_name, build.visible_closing_time) == (None, 9)


def test_replaying_a_receipt_preserves_resolved_versions() -> None:
    build = Door(version_spec="Java", versions=["Java 1.21.0"])
    build.release_declaration = {"editions": [{"edition": "Java", "claims": []}]}
    state = BuildState.of(build)
    assert state.edited(state.document()).values() == state.values()


def test_bare_edition_edit_replaces_previous_release_claims() -> None:
    build = Door(version_spec="Java", versions=["Java 1.21.0"])
    _edit(build, {"version_spec": "Bedrock"})
    assert build.release_declaration == {"editions": [{"edition": "Bedrock", "claims": []}]}
    assert build.versions == []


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


def test_server_directions_are_edited_independently() -> None:
    build = Utility(server_address="old.example", server_coordinates="1 2 3")
    _edit(build, {"server_address": "play.example", "server_command": "/warp"})
    assert (build.server_address, build.server_coordinates, build.server_command) == ("play.example", "1 2 3", "/warp")
    _edit(build, {"server_coordinates": None})
    assert build.server_coordinates is None
    assert build.extra_info == {}


def test_details_must_belong_to_the_category() -> None:
    entrance = Entrance()
    _edit(entrance, {"details": {"visible_closing_time": 3}})
    assert entrance.visible_closing_time == 3
    with pytest.raises(ValidationError):
        BuildState.of(Utility()).edited({"details": {"visible_closing_time": 3}})
    with pytest.raises(ValidationError):
        BuildState.of(entrance).edited({"details": {"orientation": "Trapdoor"}})
    with pytest.raises(ValidationError):
        BuildState.of(Door()).edited({"details": {"extension_length": 3}})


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


def test_diff_sends_unresolved_names_with_changed_tag_lists() -> None:
    state = BuildState.of(Door(extra_info={"unknown_patterns": ["Spiral"]}))
    edited = BuildState(state.spec.__replace__(miscellaneous_restrictions=("Observerless",)))
    diff = state.diff(edited)
    assert diff.keys() == {"miscellaneous_restrictions", "unresolved"}
    assert state.edited(diff).spec.unresolved == UnresolvedTags(patterns=("Spiral",))


def test_extender_orientation_accepts_short_forms() -> None:
    build = Extender(orientation="Horizontal", extension_length=3)
    _edit(build, {"details": {"orientation": "up"}})
    assert (build.orientation, build.extension_length) == ("Upward", 3)
    _edit(build, {"details": {"extension_length": None, "retraction_time": 6}})
    assert (build.extension_length, build.retraction_time) == (None, 6)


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


def test_verifying_details_cannot_be_undone() -> None:
    state = BuildState.of(Door(ai_generated=True))
    assert not state.verified
    verified = state.edited({"details_verified": True})
    assert verified.verified
    assert verified.edited({"details_verified": False}).verified


def test_changes_list_detail_fields_by_their_own_names() -> None:
    expansion = DoorParameterization(raw_description="n x 3", branches=(ExpansionBranch(opening_width="n"),))
    before = BuildState.of(Door(normal_opening_time=8))
    after = before.edited({"description": "notes", "details": {"parameterization": expansion.model_dump(mode="json")}})
    assert after.spec.door is not None
    assert after.spec.door.parameterization == expansion
    assert [name for name, _, _ in before.changes_to(after)] == ["description", "parameterization"]


def test_showcase_tags_are_captured_with_their_values() -> None:
    speed = TagDefinition(
        stable_key="speed",
        display_name="Speed",
        authority=TagAuthority.USER,
        semantic_kind=TagSemanticKind.SHOWCASE,
        value_type=TagValueType.NUMERIC,
        moderation_status=TagModerationStatus.APPROVED,
    )
    state = BuildState.of(Utility(tags=[TagAssignment(speed, Decimal("1.5"))]))
    assert state.showcase_tags == (ShowcaseTag("speed", "1.5"),)
    assert state.document()["showcase_tags"] == [{"key": "speed", "value": "1.5"}]
    edited = state.edited({"showcase_tags": [{"key": "compact"}]})
    assert edited.showcase_tags == (ShowcaseTag("compact"),)
