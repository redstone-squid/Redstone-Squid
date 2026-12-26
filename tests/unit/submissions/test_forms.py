"""Form manifests, partial validation and immutable revisioned draft operations."""

from uuid import UUID

import pytest

from squid.core.builds.form import (
    SubmissionOrigin,
    build_submission_manifest,
)
from squid.core.errors import JSONValue
from squid.core.submissions.domain import (
    DraftChange,
    DraftChangeKey,
    DraftRevisionConflictError,
    DraftSnapshot,
    DraftStatus,
    FieldOperation,
    FieldOperationKind,
)


def _valid_common_answers() -> dict[str, JSONValue]:
    return {
        "capture_width": 5,
        "capture_height": 6,
        "capture_depth": 7,
        "source_version": "26.1.2",
        "compatibility": {"editions": [{"edition": "Java", "claims": []}]},
        "credits": [{"name": "Builder"}],
        "schematic_visibility": "reviewer_only",
    }


def test_manifest_validates_category_fields_and_server_defaults() -> None:
    manifest = build_submission_manifest("en")
    answers = _valid_common_answers() | {
        "opening_width": 3,
        "opening_height": 3,
        "opening_depth": 1,
        "door_orientation": "door",
    }

    assert manifest.validate_answers("door", answers, origin=SubmissionOrigin.FABRIC) == {}
    assert "ai_generated" not in manifest.apply_defaults("door", answers, origin=SubmissionOrigin.FABRIC)
    assert manifest.validate_answers("door", answers | {"ai_generated": True}, origin=SubmissionOrigin.FABRIC) == {
        "ai_generated": "unknown_field"
    }


def test_public_schematics_require_rights_attestation_and_downloads_a_license() -> None:
    manifest = build_submission_manifest("en")
    answers = _valid_common_answers() | {
        "schematic_visibility": "public_download",
        "schematic_license": "cc_by_4_0",
        "rights_attestation": False,
    }

    assert manifest.validate_answers("other", answers, origin=SubmissionOrigin.WEB) == {
        "rights_attestation": "required_value"
    }
    del answers["schematic_license"], answers["rights_attestation"]
    assert manifest.validate_answers(
        "other", answers | {"schematic_visibility": "public_view"}, origin=SubmissionOrigin.WEB
    ) == {"rights_attestation": "required"}


def test_draft_field_operations_are_atomic_and_revisioned() -> None:
    draft = DraftSnapshot(
        id=UUID("00000000-0000-4000-8000-000000000001"),
        owner_account_id=42,
        schema_id="build_submission.v1",
        schema_revision=2,
        category="other",
        answers={"display_name": "First"},
    )
    change = DraftChange(
        base_revision=0,
        client_instance_id="fabric:device-1",
        idempotency_key=DraftChangeKey("edit-0001"),
        operations=(
            FieldOperation(
                UUID("00000000-0000-4000-8000-000000000002"),
                "display_name",
                FieldOperationKind.SET,
                "Second",
            ),
            FieldOperation(
                UUID("00000000-0000-4000-8000-000000000003"),
                "description",
                FieldOperationKind.SET,
                "Description",
            ),
        ),
    )

    updated = draft.apply(change)

    assert draft.answers == {"display_name": "First"}
    assert updated.revision == 1
    assert updated.answers == {"display_name": "Second", "description": "Description"}

    with pytest.raises(DraftRevisionConflictError) as error:
        updated.apply(change)
    assert error.value.public_context == {"expected": 0, "current": 1}


def test_draft_lifecycle_prevents_edits_while_processing() -> None:
    draft = DraftSnapshot(
        id=UUID("00000000-0000-4000-8000-000000000004"),
        owner_account_id=42,
        schema_id="build_submission.v1",
        schema_revision=2,
        category="other",
        status=DraftStatus.PROCESSING,
    )

    with pytest.raises(ValueError, match="cannot be edited"):
        draft.apply(
            DraftChange(
                base_revision=0,
                client_instance_id="web:browser-1",
                idempotency_key=DraftChangeKey("edit-0002"),
                operations=(
                    FieldOperation(
                        UUID("00000000-0000-4000-8000-000000000005"),
                        "description",
                        FieldOperationKind.SET,
                        "Late edit",
                    ),
                ),
            )
        )
