"""Unresolved tag names keep their storage shape and stay unique by normalized name."""

import pytest

from squid.core.builds.domain import Info, UnresolvedTags
from squid.core.errors import DataIntegrityError


def test_round_trip_preserves_storage_shape_and_unrelated_keys() -> None:
    info: Info = {
        "unknown_restrictions": {"component_restrictions": ["No slime"], "miscellaneous_restrictions": ["1.5 s"]},
        "unknown_patterns": ["Spiral"],
        "unknown_showcase_tags": ["Tiny"],
        "inference_review_notes": ["Check the timing"],
    }
    original = dict(info)

    UnresolvedTags.read(info).write(info)

    assert info == original


def test_adding_keeps_the_first_spelling_and_field_of_each_name() -> None:
    names = UnresolvedTags().add(
        restrictions=[("component_restrictions", "No  Slime"), ("wiring_placement_restrictions", "no slime")],
        patterns=["Spiral", "spiral", "  "],
    )

    assert names.restrictions == (("component_restrictions", "No  Slime"),)
    assert names.patterns == ("Spiral",)


def test_retain_keeps_names_still_unknown_by_normalized_form() -> None:
    names = UnresolvedTags(
        restrictions=(("component_restrictions", "No Slime"), ("animated_restrictions", "Smooth")),
        patterns=("Spiral", "Regular"),
    )

    kept = names.retain(restrictions=frozenset({"no slime"}), patterns=frozenset({"spiral"}))

    assert kept == UnresolvedTags(restrictions=(("component_restrictions", "No Slime"),), patterns=("Spiral",))


def test_retain_keeps_showcase_names_which_restriction_resolution_never_sees() -> None:
    names = UnresolvedTags(showcase=("Tiny",))

    assert names.retain(restrictions=frozenset(), patterns=frozenset()) == names


def test_writing_nothing_removes_both_keys() -> None:
    info: Info = {"unknown_restrictions": {"component_restrictions": []}, "unknown_patterns": [], "user_note": 1}  # type: ignore[typeddict-unknown-key]

    UnresolvedTags().write(info)

    assert info == {"user_note": 1}


@pytest.mark.parametrize(
    "info",
    [
        {"unknown_restrictions": ["No slime"]},
        {"unknown_restrictions": {"door_restrictions": ["No slime"]}},
        {"unknown_restrictions": {"component_restrictions": "No slime"}},
        {"unknown_patterns": [1]},
    ],
)
def test_malformed_storage_is_a_data_integrity_error(info: Info) -> None:
    with pytest.raises(DataIntegrityError):
        UnresolvedTags.read(info)
