"""Saved builds round-trip through edit-form answers without changing what the user did not touch."""

from decimal import Decimal

import pytest

from squid.core.builds.application.edit_answers import BuildAnswers, CatalogueOptions
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.domain import BuildStatus
from squid.core.builds.form import ChoiceOption
from squid.core.builds.models import Build, Door, Extender, Utility
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition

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


def test_one_changed_dimension_sends_the_whole_size() -> None:
    changes = _changes(_door(), {"opening_height": 3})

    assert changes.keys() == {"details"}
    assert changes["details"]["door_dimensions"] == [2, 3, None]


def test_clearing_a_text_field_clears_it() -> None:
    door = _door()
    door.display_name = "Fast door"

    assert _changes(door, {"display_name": "  "}) == {"display_name": None}
