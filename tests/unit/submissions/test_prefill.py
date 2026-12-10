"""Inference prefill cannot fabricate required values or promote unknown tags."""

from dataclasses import replace
from uuid import uuid4

from squid.core.builds.domain import BuildCategory, BuildSpec, DoorSpec, MediaLink, UnresolvedTags
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims
from squid.core.builds.form import ChoiceOption, SubmissionOrigin, build_submission_manifest
from squid.core.submissions.application.prefill import project_submission
from squid.core.submissions.domain import DraftSnapshot
from squid.core.submissions.domain.finalization import SubmissionArtifactReadiness
from squid.core.submissions.domain.normalization import normalize_submission


def test_missing_category_is_retained_for_correction() -> None:
    result = project_submission(BuildSpec(), build_submission_manifest(), {}, origin=SubmissionOrigin.DISCORD)
    assert result.category is None
    assert result.answers == {}
    assert result.unresolved == ("category",)


def test_known_labels_become_keys_and_unknown_names_remain_proposals() -> None:
    draft = BuildSpec(
        patterns=("Regular", "New pattern"),
        component_restrictions=("Observerless",),
        version_spec="Java 1.21.0",
    ).with_category(BuildCategory.DOOR)
    result = project_submission(
        draft,
        build_submission_manifest(),
        {
            "approved_patterns": (ChoiceOption("regular", "Regular"),),
            "approved_restrictions": (ChoiceOption("observerless", "Observerless"),),
            "approved_source_versions": (ChoiceOption("Java 1.21.0", "Java 1.21.0"),),
        },
        origin=SubmissionOrigin.FABRIC,
    )
    assert result.answers["patterns"] == ["regular"]
    assert result.answers["pattern_proposals"] == ["New pattern"]
    assert result.answers["restrictions"] == ["observerless"]
    assert "source_version" not in result.answers
    assert (
        result.answers["compatibility"]
        == BuildCompatibility.from_json(
            {"editions": [{"edition": "Java", "claims": [{"kind": "exact", "first": "1.21.0"}]}]}
        ).to_json()
    )
    assert result.answers["schematic_visibility"] == "reviewer_only"
    assert {"include_inventories", "include_free_text"}.isdisjoint(result.answers)
    assert "rights_attestation" not in result.answers


def test_discord_drafts_do_not_keep_an_exported_version() -> None:
    # From form revision 4 only capture clients are asked which version a build was exported from.
    draft = BuildSpec(version_spec="Java 1.21.0").with_category(BuildCategory.DOOR)
    result = project_submission(
        draft,
        build_submission_manifest(),
        {"approved_source_versions": (ChoiceOption("Java 1.21.0", "Java 1.21.0"),)},
        origin=SubmissionOrigin.DISCORD,
    )
    assert "source_version" not in result.answers
    assert "version_compatibility" not in result.answers


def test_compatibility_range_is_not_an_exact_source_version() -> None:
    draft = BuildSpec(
        category=BuildCategory.DOOR,
        version_spec="1.20+",
        versions=("Java 1.21.0",),
        details=DoorSpec(door_dimensions=(2, None, None)),
    )
    result = project_submission(
        draft,
        build_submission_manifest(),
        {
            "approved_source_versions": (ChoiceOption("Java 1.21.0", "Java 1.21.0"),),
        },
        origin=SubmissionOrigin.FABRIC,
    )
    assert "source_version" not in result.answers
    assert "opening_height" not in result.answers
    assert "door_orientation" not in result.answers
    assert "version_compatibility" not in result.answers


def test_invalid_inferred_values_are_flagged_for_correction() -> None:
    result = project_submission(
        BuildSpec(category=BuildCategory.OTHER, dimensions=(-1, None, None)),
        build_submission_manifest(),
        {},
        origin=SubmissionOrigin.DISCORD,
    )
    assert "capture_width" not in result.answers
    assert result.unresolved == ("capture_width",)


def test_names_inference_could_not_resolve_become_proposals() -> None:
    draft = BuildSpec(
        patterns=("Regular",),
        component_restrictions=("Observerless",),
        unresolved=UnresolvedTags(
            restrictions=(("wiring_placement_restrictions", "Floating wires"),), patterns=("Spiral",)
        ),
    ).with_category(BuildCategory.DOOR)
    result = project_submission(
        draft,
        build_submission_manifest(),
        {
            "approved_patterns": (ChoiceOption("regular", "Regular"),),
            "approved_restrictions": (ChoiceOption("observerless", "Observerless"),),
        },
        origin=SubmissionOrigin.DISCORD,
    )
    assert result.answers["restrictions"] == ["observerless"]
    assert result.answers["wiring_restriction_proposals"] == ["Floating wires"]
    assert result.answers["patterns"] == ["regular"]
    assert result.answers["pattern_proposals"] == ["Spiral"]


def test_general_pattern_fields_are_added_without_rewriting_pinned_forms() -> None:
    source = BuildSpec(category=BuildCategory.ENTRANCE, unresolved=UnresolvedTags(patterns=("Spiral Staircase",)))
    current = project_submission(source, build_submission_manifest(), {}, origin=SubmissionOrigin.DISCORD)
    pinned = project_submission(source, build_submission_manifest(revision=7), {}, origin=SubmissionOrigin.DISCORD)

    assert current.unresolved == ()
    assert current.answers["pattern_proposals"] == ["Spiral Staircase"]
    assert pinned.unresolved == ("pattern_proposals",)
    assert "pattern_proposals" not in pinned.answers


def test_external_links_are_form_answers_in_revision_six_and_remain_references_on_older_forms() -> None:
    source = BuildSpec(
        links=(
            MediaLink("https://imgur.com/a/example", "image"),
            MediaLink("https://youtu.be/example", "video"),
            MediaLink("https://example.test/world.zip", "world-download"),
        ),
    ).with_category(BuildCategory.DOOR)
    result = project_submission(source, build_submission_manifest(), {}, origin=SubmissionOrigin.DISCORD)
    assert result.answers["links"] == [
        {"url": "https://imgur.com/a/example", "kind": "image"},
        {"url": "https://youtu.be/example", "kind": "video"},
        {"url": "https://example.test/world.zip", "kind": "world-download"},
    ]
    by_kind = project_submission(source, build_submission_manifest(revision=15), {}, origin=SubmissionOrigin.DISCORD)
    assert by_kind.answers["image_urls"] == ["https://imgur.com/a/example"]
    old = project_submission(source, build_submission_manifest(revision=5), {}, origin=SubmissionOrigin.DISCORD)
    assert {"image_urls", "video_urls", "world_download_urls"}.isdisjoint(old.answers)


def test_unknown_restrictions_retain_their_categories_through_normalization() -> None:
    source = BuildSpec(
        unresolved=UnresolvedTags(
            restrictions=(
                ("wiring_placement_restrictions", "Seamless"),
                ("animated_restrictions", "Full Sync"),
                ("component_restrictions", "Contained"),
                ("miscellaneous_restrictions", "Other"),
            )
        ),
    ).with_category(BuildCategory.DOOR)
    manifest = build_submission_manifest()
    projected = project_submission(source, manifest, {}, origin=SubmissionOrigin.DISCORD)
    assert projected.unresolved == ()
    answers = manifest.apply_defaults("door", projected.answers, origin=SubmissionOrigin.DISCORD)
    snapshot = DraftSnapshot(uuid4(), 1, manifest.schema_id, manifest.revision, "door", answers=answers)
    normalized = normalize_submission(
        snapshot, answers, SubmissionArtifactReadiness(), None, origin=SubmissionOrigin.DISCORD
    )
    assert normalized.tags.restriction_proposal_fields == (
        ("wiring_placement_restrictions", "Seamless"),
        ("animated_restrictions", "Full Sync"),
        ("component_restrictions", "Contained"),
    )
    assert normalized.tags.restriction_proposals == ("Other",)
    old = project_submission(source, build_submission_manifest(revision=6), {}, origin=SubmissionOrigin.DISCORD)
    assert old.answers["restriction_proposals"] == ["Seamless", "Full Sync", "Contained", "Other"]


def test_volume_only_submission_keeps_measurement_precision() -> None:
    source = BuildSpec(
        category=BuildCategory.DOOR,
        reported_volume=96,
        reported_volume_approximate=True,
        details=DoorSpec(normal_opening_time=8, normal_opening_time_approximate=True, normal_closing_time=12),
    )
    manifest = build_submission_manifest()
    projected = project_submission(source, manifest, {}, origin=SubmissionOrigin.DISCORD)
    assert projected.unresolved == ()
    assert projected.answers["reported_volume"] == 96
    assert projected.answers["opening_time_approximate"] is True

    answers = manifest.apply_defaults("door", projected.answers, origin=SubmissionOrigin.DISCORD)
    snapshot = DraftSnapshot(uuid4(), 1, manifest.schema_id, manifest.revision, "door", answers=answers)
    normalized = normalize_submission(
        snapshot, answers, SubmissionArtifactReadiness(), None, origin=SubmissionOrigin.DISCORD
    )
    assert normalized.spec == replace(source, compatibility=BuildCompatibility((EditionClaims("Java"),)))
