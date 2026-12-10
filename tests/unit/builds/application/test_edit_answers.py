"""Saved builds round-trip through edit-form answers without changing what the user did not touch."""

from decimal import Decimal

import pytest

from squid.core.builds.application.edit_answers import BuildAnswers, CatalogueOptions
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.expandable_size import FixedAxis, with_axis
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.builds.form import ChoiceOption, build_edit_manifest
from squid.core.builds.models import Build, Door, Extender, Utility
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition
from tests.support.expansion import expansion_document

OPTIONS = {
    "approved_restrictions": (ChoiceOption("seamless", "Seamless"), ChoiceOption("flush", "Flush")),
    "approved_patterns": (ChoiceOption("piston-door", "Piston Door"),),
}


def _door() -> Door:
    door = Door(id=1, submission_status=BuildStatus.APPROVED, submitter_account_id=1, orientation="Door")
    door.door_width, door.door_height = 2, 2
    door.wiring_placement_restrictions = ["Seamless"]
    door.miscellaneous_restrictions = ["Hand-wired"]
    door.patterns = ["Piston Door"]
    return door


def _extender() -> Extender:
    extender = Extender(id=2, submission_status=BuildStatus.APPROVED, submitter_account_id=1)
    extender.orientation, extender.extension_length, extender.retraction_time = "Upward", 4, 6
    return extender


def _utility() -> Utility:
    utility = Utility(id=3, submission_status=BuildStatus.APPROVED, submitter_account_id=1, versions=["Java 1.21.0"])
    compact = TagDefinition(
        id=1,
        stable_key="compact",
        display_name="Compact",
        authority=TagAuthority.USER,
        semantic_kind=TagSemanticKind.SHOWCASE,
        value_type=TagValueType.NONE,
        moderation_status=TagModerationStatus.APPROVED,
    )
    speed = TagDefinition(
        id=2,
        stable_key="speed",
        display_name="Speed",
        authority=TagAuthority.USER,
        semantic_kind=TagSemanticKind.SHOWCASE,
        value_type=TagValueType.NUMERIC,
        moderation_status=TagModerationStatus.APPROVED,
    )
    utility.tags = [TagAssignment(compact), TagAssignment(speed, Decimal("1.5"))]
    utility.server_address = "play.example.com"
    return utility


def _changes(
    build: Build,
    answers: dict | None = None,
    *,
    options: CatalogueOptions = OPTIONS,
) -> dict:
    """The edit document the editor sends after changing `answers`."""
    before = BuildAnswers.of(build, options)
    state = BuildState.of(build)
    after = before.answers | (answers or {})
    return state.diff(before.edited(state, after, options))


@pytest.mark.parametrize("build", [_door(), _extender(), _utility()], ids=["door", "extender", "utility"])
def test_an_untouched_build_produces_no_changes(build: Build) -> None:
    assert _changes(build) == {}


@pytest.mark.parametrize("build", [_door(), _extender(), _utility()], ids=["door", "extender", "utility"])
def test_every_answer_is_a_field_of_the_edit_form(build: Build) -> None:
    fields = {field.id for field in build_edit_manifest().fields_for(build.category.value.lower())}

    assert BuildAnswers.of(build, OPTIONS).answers.keys() <= fields


def test_legacy_versions_are_editable_as_release_claims_alongside_showcase_tags() -> None:
    before = BuildAnswers.of(_utility(), OPTIONS)

    assert (
        before.answers["compatibility"]
        == BuildCompatibility((EditionClaims("Java", (ReleaseClaim("exact", "1.21.0"),)),)).to_json()
    )
    assert before.answers["showcase_tags"] == [{"key": "compact"}, {"key": "speed", "value": "1.5"}]
    changes = {
        "compatibility": BuildCompatibility((EditionClaims("Bedrock"),)).to_json(),
        "showcase_tags": [{"key": "compact"}, {"key": "tileable"}],
    }
    assert _changes(_utility(), changes) == changes


def test_changing_only_a_showcase_tag_value_changes_the_tags() -> None:
    changes = _changes(_utility(), {"showcase_tags": [{"key": "compact"}, {"key": "speed", "value": "2"}]})

    assert changes == {"showcase_tags": [{"key": "compact"}, {"key": "speed", "value": "2"}]}


def test_general_pattern_answers_survive_an_unrelated_edit() -> None:
    build = _utility()
    build.patterns = ["Spiral"]
    build.extra_info = {"unknown_patterns": ["Spiral Staircase"]}
    options = {"approved_patterns": (ChoiceOption("spiral", "Spiral"),)}
    before = BuildAnswers.of(build, options)

    assert before.answers["patterns"] == ["spiral"]
    assert before.unresolved.patterns == ("Spiral Staircase",)
    assert _changes(build, {"description": "Requires Carpet mod"}, options=options) == {
        "description": "Requires Carpet mod"
    }


def test_names_without_a_catalogue_entry_are_listed_as_other_restrictions() -> None:
    before = BuildAnswers.of(_door(), OPTIONS)

    assert before.answers["restrictions"] == ["seamless"]
    assert before.answers["restriction_proposals"] == ["Hand-wired"]
    assert before.unresolved.restrictions == (("miscellaneous_restrictions", "Hand-wired"),)

    # Saving files resolved names by tag type, so they all travel in one list.
    assert _changes(_door(), {"restrictions": ["flush"]}) == {
        "wiring_placement_restrictions": [],
        "miscellaneous_restrictions": ["Flush"],
        "unresolved": {"restrictions": [["miscellaneous_restrictions", "Hand-wired"]], "patterns": [], "showcase": []},
    }


def test_removing_an_unmatched_name_is_a_change() -> None:
    changes = _changes(_door(), {"restriction_proposals": []})

    assert changes["miscellaneous_restrictions"] == ["Seamless"]
    assert changes["unresolved"] == {"restrictions": [], "patterns": [], "showcase": []}
    assert "patterns" not in changes


def test_unofficial_names_keep_their_restriction_list_and_new_ones_go_to_miscellaneous() -> None:
    door = _door()
    door.extra_info = {"unknown_restrictions": {"wiring_placement_restrictions": ["Hand-wired"]}}

    changes = _changes(door, {"restriction_proposals": ["Hand-wired", "Glassless"]})

    assert changes["unresolved"]["restrictions"] == [
        ["wiring_placement_restrictions", "Hand-wired"],
        ["miscellaneous_restrictions", "Glassless"],
    ]


def test_unofficial_showcase_names_are_edited_without_touching_restrictions() -> None:
    changes = _changes(_door(), {"showcase_tag_proposals": ["Speedrun"]})

    assert changes == {"unresolved": {"restrictions": [], "patterns": [], "showcase": ["Speedrun"]}}


def test_edits_pinned_before_unofficial_names_were_answers_keep_them() -> None:
    before = BuildAnswers.of(_door(), OPTIONS, revision=20)
    state = BuildState.of(_door())

    assert "restriction_proposals" not in before.answers
    edited = before.edited(state, before.answers | {"restrictions": []}, OPTIONS)
    assert edited.spec.unresolved.restrictions == (("miscellaneous_restrictions", "Hand-wired"),)


def test_one_changed_dimension_sends_the_whole_size() -> None:
    changes = _changes(_door(), {"opening_height": 3})

    assert changes.keys() == {"details"}
    assert changes["details"]["door_dimensions"] == [2, 3, None]


def test_door_types_use_the_stored_spelling() -> None:
    assert BuildAnswers.of(_door(), OPTIONS).answers["door_orientation"] == "door"
    assert _changes(_door(), {"door_orientation": "skydoor"})["details"]["orientation"] == "Skydoor"


def test_an_extender_keeps_its_direction_unless_changed() -> None:
    assert BuildAnswers.of(_extender(), OPTIONS).answers["movement_orientation"] == "vertical_up"
    assert _changes(_extender()) == {}
    assert _changes(_extender(), {"movement_orientation": "horizontal"})["details"]["orientation"] == "Horizontal"


def test_extender_timings_are_answers() -> None:
    extender = Extender(id=2, submission_status=BuildStatus.APPROVED, submitter_account_id=1, extension_time=8)
    before = BuildAnswers.of(extender, OPTIONS)

    assert (before.answers["extension_time"], before.answers["retraction_time"]) == (8, None)
    assert _changes(extender, {"retraction_time": 6})["details"]["retraction_time"] == 6


def test_clearing_a_text_field_clears_it() -> None:
    door = _door()
    door.display_name = "Fast door"

    assert _changes(door, {"display_name": "  "}) == {"display_name": None}


def test_expansion_facts_are_an_answer_that_replaces_the_stored_document() -> None:
    door = _door()
    door.parameterization = document = expansion_document()
    answers = BuildAnswers.of(door, OPTIONS).answers
    edited = with_axis(document, "depth", FixedAxis(2))
    assert edited is not None

    assert answers["door_expansion"] == document.model_dump(mode="json")
    assert _changes(door) == {}
    assert _changes(door, {"door_expansion": edited.model_dump(mode="json")})["details"]["parameterization"] == (
        edited.model_dump(mode="json")
    )
    assert _changes(door, {"door_expansion": None})["details"]["parameterization"] is None
