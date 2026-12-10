"""Build form answers read from a spec and back."""

from squid.core.builds.domain import BuildCategory, BuildSpec, DoorSpec, ExtenderSpec, MediaLink
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.form import build_edit_manifest
from squid.core.builds.form.binding import answers_from_spec, spec_from_answers


def _door() -> BuildSpec:
    return BuildSpec(
        category=BuildCategory.DOOR,
        display_name="Vault",
        timing_convention=TimingConvention.MID,
        dimensions=(9, 8, None),
        compatibility=BuildCompatibility((EditionClaims("Java", (ReleaseClaim("exact", "1.20.4"),)),)),
        credits=tuple(name_credits(["Alice"], legacy=True)),
        links=(MediaLink("https://example.com/a.png", "image"),),
        server_address="play.example.com",
        details=DoorSpec(
            orientation="Skydoor",
            door_dimensions=(3, 3, 1),
            normal_opening_time=20,
            normal_closing_time=6,
            visible_closing_time=15,
            closing_reset_time=4,
        ),
    )


def test_door_and_extender_round_trip_through_answers() -> None:
    extender = BuildSpec(
        category=BuildCategory.EXTENDER,
        compatibility=BuildCompatibility((EditionClaims("Bedrock"),)),
        details=ExtenderSpec(
            orientation="Upward", extension_length=3, retraction_time=6, extension_reset_time=2, retraction_reset_time=4
        ),
    )
    legacy = answers_from_spec(extender, revision=16)
    assert "extension_reset_time" not in legacy
    assert "retraction_reset_time" not in legacy
    assert answers_from_spec(extender).keys() <= {field.id for field in build_edit_manifest().fields_for("extender")}
    for spec in (_door(), extender):
        assert spec_from_answers(spec.category, answers_from_spec(spec)) == spec


def test_answers_use_form_names_and_encodings() -> None:
    answers = answers_from_spec(_door())
    assert (answers["door_orientation"], answers["opening_time"], answers["closing_reset_time"]) == ("skydoor", 20, 4)
    assert answers["timing_convention"] == "mid"
    assert (answers["closing_time"], answers["visible_closing_time"]) == (6, 15)
    assert answers["links"] == [{"url": "https://example.com/a.png", "kind": "image"}]
    assert answers.keys() <= {field.id for field in build_edit_manifest().fields_for("door")}


def test_revision_fifteen_lists_links_by_kind() -> None:
    answers = answers_from_spec(_door(), revision=15)
    assert answers["image_urls"] == ["https://example.com/a.png"]
    assert "links" not in answers
    assert "timing_convention" not in answers
    assert spec_from_answers(BuildCategory.DOOR, answers).links == _door().links


def test_a_malformed_link_drops_only_itself() -> None:
    answers = {"links": [{"url": "not a url", "kind": "image"}, {"url": "https://example.com/v", "kind": "video"}]}
    assert spec_from_answers(None, answers).links == (MediaLink("https://example.com/v", "video"),)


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
