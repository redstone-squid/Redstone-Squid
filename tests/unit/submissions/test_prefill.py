"""Inference prefill cannot fabricate required values or promote unknown tags."""

from uuid import uuid4

from squid.core.builds.domain import BuildSpec, UnresolvedTags
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.builds.form import ChoiceOption, SubmissionOrigin, build_submission_manifest
from squid.core.submissions.application.prefill import project_submission
from squid.core.submissions.domain import DraftSnapshot
from squid.core.submissions.domain.finalization import SubmissionArtifactReadiness
from squid.core.submissions.domain.normalization import normalize_submission


def test_known_labels_become_keys_and_unknown_names_remain_proposals() -> None:
    draft = BuildSpec(
        patterns=("Regular", "New pattern"),
        component_restrictions=("Observerless",),
        compatibility=BuildCompatibility((EditionClaims("Java", (ReleaseClaim("exact", "1.21.0"),)),)),
        version_spec="Java 1.21, some snapshot",
    ).with_category(BuildKind.DOOR)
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
    assert "compatibility" in result.unresolved
    assert (
        result.answers["compatibility"]
        == BuildCompatibility.from_json(
            {"editions": [{"edition": "Java", "claims": [{"kind": "exact", "first": "1.21.0"}]}]}
        ).to_json()
    )
    assert result.answers["schematic_visibility"] == "reviewer_only"
    assert {"include_inventories", "include_free_text"}.isdisjoint(result.answers)
    assert "rights_attestation" not in result.answers


def test_invalid_inferred_values_are_flagged_for_correction() -> None:
    result = project_submission(
        BuildSpec(category=BuildKind.OTHER, dimensions=(-1, None, None)),
        build_submission_manifest(),
        {},
        origin=SubmissionOrigin.DISCORD,
    )
    assert "capture_width" not in result.answers
    assert result.unresolved == ("capture_width",)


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
    ).with_category(BuildKind.DOOR)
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
