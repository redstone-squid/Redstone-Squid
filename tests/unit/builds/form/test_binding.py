"""Build form answers read from a spec and back."""

from squid.core.builds.domain import BuildCategory, BuildSpec, DoorSpec, ExtenderSpec, MediaLink
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.form import build_edit_manifest
from squid.core.builds.form.binding import answers_from_spec, spec_from_answers


def _door() -> BuildSpec:
    return BuildSpec(
        category=BuildCategory.DOOR,
        display_name="Vault",
        dimensions=(9, 8, None),
        versions=("Java 1.20.4",),
        credits=tuple(name_credits(["Alice"], legacy=True)),
        links=(MediaLink("https://example.com/a.png", "image"),),
        server_address="play.example.com",
        details=DoorSpec(
            orientation="Skydoor",
            door_dimensions=(3, 3, 1),
            normal_opening_time=20,
            closing_reset_time=4,
        ),
    )


def test_door_and_extender_round_trip_through_answers() -> None:
    extender = BuildSpec(
        category=BuildCategory.EXTENDER,
        details=ExtenderSpec(orientation="Upward", extension_length=3, retraction_time=6),
    )
    for spec in (_door(), extender):
        assert spec_from_answers(spec.category, answers_from_spec(spec)) == spec


def test_answers_use_form_names_and_encodings() -> None:
    answers = answers_from_spec(_door())
    assert (answers["door_orientation"], answers["opening_time"], answers["closing_reset_time"]) == ("skydoor", 20, 4)
    assert answers["image_urls"] == ["https://example.com/a.png"]
    assert answers.keys() <= {field.id for field in build_edit_manifest().fields_for("door")}


def test_older_revisions_name_creators_and_have_no_links() -> None:
    answers = answers_from_spec(_door(), revision=4)
    assert answers["creators"] == ["Alice"]
    assert "credits" not in answers
    assert "image_urls" not in answers
    assert spec_from_answers(BuildCategory.DOOR, answers).credits == _door().credits


def test_incomplete_answers_become_unknown_values() -> None:
    spec = spec_from_answers(
        BuildCategory.DOOR, {"display_name": "  ", "opening_width": True, "movement_orientation": "sideways"}
    )
    assert spec.display_name is None
    assert spec.details == DoorSpec()
    assert spec_from_answers(BuildCategory.EXTENDER, {"movement_orientation": "sideways"}).details == ExtenderSpec()
