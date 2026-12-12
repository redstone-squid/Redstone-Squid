"""Form manifests, partial validation and immutable revisioned draft operations."""

from collections.abc import Mapping
from dataclasses import replace
from uuid import UUID

import anyio
import pytest
from anyio.lowlevel import checkpoint

from squid.core.builds.form import (
    CheckedInFormManifestRegistry,
    ChoiceOption,
    FieldRule,
    SubmissionOrigin,
    build_edit_manifest,
    build_submission_manifest,
)
from squid.core.errors import JSONValue
from squid.core.submissions.application import FormOptionSet, SubmissionFormService
from squid.core.submissions.domain import (
    DraftChange,
    DraftChangeKey,
    DraftRevisionConflictError,
    DraftSnapshot,
    DraftStatus,
    FieldOperation,
    FieldOperationKind,
)
from squid.core.validation import FieldErrorCode
from squid_ui.content.text import Localization


class FakeOptionCatalog:
    async def options(self, source: str, category: str, *, locale: str | None) -> FormOptionSet:
        assert locale == "en"
        return FormOptionSet(source, category, 7, (ChoiceOption("slimestone", "Slimestone"),))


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


def test_new_submission_defaults_to_java_and_allows_bedrock_without_a_release() -> None:
    manifest = build_submission_manifest("en")
    answers = _valid_common_answers()
    del answers["compatibility"]
    compatibility = manifest.apply_defaults("other", answers, origin=SubmissionOrigin.WEB)["compatibility"]
    assert isinstance(compatibility, dict)
    compatibility.clear()
    assert manifest.apply_defaults("other", answers, origin=SubmissionOrigin.WEB)["compatibility"] == {
        "editions": [{"edition": "Java", "claims": []}]
    }
    answers["compatibility"] = {"editions": [{"edition": "Bedrock", "claims": []}]}
    assert manifest.validate_answers("other", answers, origin=SubmissionOrigin.WEB) == {}
    answers["compatibility"] = {"editions": []}
    assert manifest.validate_answers("other", answers, origin=SubmissionOrigin.WEB) == {"compatibility": "wrong_type"}


def test_public_download_requires_license_and_true_rights_attestation() -> None:
    manifest = build_submission_manifest("en")
    answers = _valid_common_answers() | {
        "schematic_visibility": "public_download",
        "schematic_license": "cc_by_4_0",
        "rights_attestation": False,
    }

    assert manifest.validate_answers("other", answers, origin=SubmissionOrigin.WEB) == {
        "rights_attestation": "required_value"
    }


def test_partial_validation_allows_incomplete_draft_but_rejects_wrong_values() -> None:
    manifest = build_submission_manifest("en")

    assert manifest.validate_answers(
        "extender",
        {"extension_length": 0},
        origin=SubmissionOrigin.DISCORD,
        require_complete=False,
    ) == {"extension_length": "below_minimum"}


def test_transition_uses_all_inputs_and_distinguishes_rules_on_the_same_field() -> None:
    def no_later_than_opening(value: JSONValue, related: Mapping[str, JSONValue]) -> bool:
        opening = related["opening_time"]
        assert type(value) is int
        assert type(opening) is int
        return value <= opening

    def no_later_than_closing(value: JSONValue, related: Mapping[str, JSONValue]) -> bool:
        closing = related["closing_time"]
        assert type(value) is int
        assert type(closing) is int
        return value <= closing

    manifest = build_edit_manifest()
    door = manifest.category("door")
    rules = (
        FieldRule("opening_limit", FieldErrorCode.ABOVE_MAXIMUM, no_later_than_opening, ("opening_time",)),
        FieldRule("closing_limit", FieldErrorCode.ABOVE_MAXIMUM, no_later_than_closing, ("closing_time",)),
    )
    door = replace(
        door,
        sections=tuple(
            replace(
                section,
                fields=tuple(
                    replace(field, rules=rules) if field.id == "visible_opening_time" else field
                    for field in section.fields
                ),
            )
            for section in door.sections
        ),
    )
    manifest = replace(manifest, categories=(door,))
    before: dict[str, JSONValue] = {"opening_time": 4, "visible_opening_time": 6, "closing_time": 8}
    origin = SubmissionOrigin.DISCORD

    violations = manifest.answer_issues("door", before | {"closing_time": 5}, origin=origin)
    assert [issue.model_dump(mode="json") for issue in violations] == [
        {
            "field": "visible_opening_time",
            "code": "rule_failed",
            "params": {"rule": rule, "reason": "above_maximum"},
        }
        for rule in ("opening_limit", "closing_limit")
    ]
    assert manifest.validate_answers("door", before, origin=origin) == {"visible_opening_time": "above_maximum"}
    assert manifest.validate_transition("door", before, before | {"display_name": "New name"}, origin=origin) == {}
    assert manifest.validate_transition("door", before, before | {"opening_time": 5}, origin=origin) == {
        "visible_opening_time": "above_maximum"
    }
    assert manifest.validate_transition("door", before, before | {"closing_time": 5}, origin=origin) == {
        "visible_opening_time": "above_maximum"
    }
    assert manifest.validate_transition("door", before, before | {"opening_time": 6}, origin=origin) == {}
    assert manifest.validate_answers("door", {"visible_opening_time": 6, "opening_time": "bad"}, origin=origin) == {
        "opening_time": "wrong_type"
    }


@pytest.mark.asyncio
async def test_manifest_localization_is_isolated_between_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    def prefixed_localization(locale: str | None) -> Localization:
        prefix = locale or "default"
        return Localization(locale="fr", resources=(f"submissions-name-and-credits = {prefix}:Build identity",))

    monkeypatch.setattr("squid.core.builds.form.manifest.localization_for", prefixed_localization)
    titles: dict[str, str] = {}

    async def build_for(locale: str) -> None:
        await checkpoint()
        titles[locale] = build_submission_manifest(locale).common_sections[0].title

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(build_for, "alpha")
        tasks.start_soon(build_for, "beta")

    assert titles == {"alpha": "alpha:Build identity", "beta": "beta:Build identity"}


@pytest.mark.asyncio
async def test_dynamic_options_remain_category_aware() -> None:
    service = SubmissionFormService(FakeOptionCatalog(), CheckedInFormManifestRegistry())

    option_set = await service.options("approved_patterns", "door", locale="en")

    assert (await service.manifest(locale="en")).category("door").code == "door"
    assert option_set == FormOptionSet(
        "approved_patterns",
        "door",
        7,
        (ChoiceOption("slimestone", "Slimestone"),),
    )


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
    ).transition(DraftStatus.PROCESSING)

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


@pytest.mark.parametrize(
    "answers",
    [{}, {"capture_width": 5, "schematic_visibility": "public_download"}, _valid_common_answers()],
)
def test_progress_counts_the_required_answers_finalization_asks_for(answers: dict[str, JSONValue]) -> None:
    manifest = build_submission_manifest("en")
    issues = manifest.validate_answers("door", answers, origin=SubmissionOrigin.WEB)

    progress = manifest.progress("door", answers, origin=SubmissionOrigin.WEB)

    assert set(progress.missing) == {field_id for field_id, reason in issues.items() if reason == "required"}
    assert sum(section.required - section.filled for section in progress.sections) == len(progress.missing)
    assert [section.section_id for section in progress.sections] == [
        section.id for section in manifest.sections("door")
    ]


def test_progress_skips_optional_fields() -> None:
    manifest = build_submission_manifest("en")

    required = manifest.progress("door", {}, origin=SubmissionOrigin.WEB).missing
    relaxed = manifest.progress("door", {}, origin=SubmissionOrigin.WEB, optional=frozenset({"credits"}))

    assert "credits" in required
    assert relaxed.missing == tuple(field_id for field_id in required if field_id != "credits")
