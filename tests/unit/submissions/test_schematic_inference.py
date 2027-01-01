"""Schematic suggestions retain evidence without inventing semantic build facts."""

from dataclasses import replace
from functools import partial
from uuid import uuid4

import pytest
from pytest_mock import MockerFixture

from squid.core.actors import UserActor
from squid.core.builds.form import CheckedInFormManifestRegistry, ChoiceOption, SubmissionOrigin
from squid.core.errors import NotFoundError
from squid.core.schematics.domain.components import OldestRelease
from squid.core.schematics.domain.doors.detection import detect_cycle
from squid.core.submissions.application.forms import FormOptionSet, SubmissionFormService
from squid.core.submissions.application.schematic_inference import SchematicSubmissionInference
from squid.core.submissions.application.schematics import DraftSchematicService
from squid.core.submissions.domain.schematics import DraftSchematic, DraftSchematicState
from squid.core.submissions.errors import DraftAccessDeniedError
from tests.unit.schematics.fakes import make_analysis
from tests.unit.submissions.test_api_contract import stored_draft


class Options:
    async def options(self, source: str, category: str, *, locale: str | None) -> FormOptionSet:
        values = (
            (ChoiceOption("source-java", "Java 1.21.0"),)
            if source == "approved_source_versions"
            else (ChoiceOption("no_slime_blocks", "No Slime Blocks"), ChoiceOption("no_observers", "No Observers"))
        )
        return FormOptionSet(source, category, 1, values)


@pytest.fixture
def inference(mocker: MockerFixture) -> SchematicSubmissionInference:
    versions = mocker.Mock()
    versions.label_for_data_version = mocker.AsyncMock(return_value="Java 1.21.0")
    return SchematicSubmissionInference(SubmissionFormService(Options(), CheckedInFormManifestRegistry()), versions)


async def test_suggestions_preserve_player_answers_and_leave_semantic_fields_unknown(
    inference: SchematicSubmissionInference,
) -> None:
    draft = stored_draft()
    draft = replace(draft, origin=SubmissionOrigin.CLI, snapshot=replace(draft.snapshot, answers={"capture_width": 99}))
    analysis = make_analysis()
    analysis = replace(
        analysis,
        metrics=replace(
            analysis.metrics,
            declared_name="My door",
            declared_author="Alice",
            source_data_version=100,
            block_counts={"minecraft:stone": 41, "minecraft:observer[facing=up]": 1},
        ),
    )
    result = await inference.suggest(draft, uuid4(), DraftSchematicState.READY, analysis)
    values = {suggestion.field_id: suggestion.value for suggestion in result.suggestions}
    empty = await inference.suggest(draft, result.upload_id, DraftSchematicState.READY, analysis, empty_only=True)
    assert empty.draft_revision == draft.snapshot.revision
    assert {s.field_id for s in empty.suggestions} == values.keys() - {"capture_width"}
    assert values["capture_width"] == 3
    assert values["display_name"] == "My door"
    assert values["source_version"] == "source-java"
    assert values["restrictions"] == ["no_slime_blocks"]
    assert result.oldest_release == OldestRelease("1.11.0", "observer")
    assert isinstance(values["credits"], list)
    assert values["credits"][0] == {
        "name": "Alice",
        "kind": "name",
        "username": None,
        "subject": None,
        "role": "creator",
        "attribution": "explicit",
        "source_message_id": None,
    }
    assert draft.snapshot.answers == {"capture_width": 99}
    assert all(detection.status == "not_detected" and detection.value is None for detection in result.detections)
    assert {"category", "opening_width", "door_orientation", "opening_time", "closing_time"} <= {
        detection.field_id for detection in result.detections
    }
    assert not {"version_compatibility", "opening_width", "rights_attestation"}.intersection(values)


async def test_frameless_opening_is_reported_but_never_filled_in(inference: SchematicSubmissionInference) -> None:
    panel = {(x, y, 0): "minecraft:stone" for x in range(4) for y in range(3)}
    door = detect_cycle({}, panel, {}, {"minecraft:stone"})
    result = await inference.suggest(
        stored_draft(), uuid4(), DraftSchematicState.READY, replace(make_analysis(), door=door)
    )
    found = {item.field_id: (item.status, item.value) for item in result.detections}
    assert found["opening_width"] == ("ambiguous", 4)
    assert found["opening_height"] == ("ambiguous", 3)
    assert found["patterns"] == ("ambiguous", [["regular"]])
    assert not {"opening_width", "opening_height", "patterns"} & {item.field_id for item in result.suggestions}


async def test_untrusted_metadata_is_validated_and_source_version_respects_origin(
    inference: SchematicSubmissionInference,
) -> None:
    draft = stored_draft()
    draft = replace(draft, origin=SubmissionOrigin.DISCORD)
    analysis = make_analysis()
    analysis = replace(
        analysis,
        metrics=replace(
            analysis.metrics,
            declared_name="x" * 10000,
            declared_author="x" * 10000,
            source_data_version=100,
        ),
    )
    result = await inference.suggest(draft, uuid4(), DraftSchematicState.READY, analysis)
    assert {suggestion.field_id for suggestion in result.suggestions} == {
        "capture_width",
        "capture_height",
        "capture_depth",
        "dimensions_approximate",
    }


async def test_draft_and_file_access_are_checked_before_returning_metadata(mocker: MockerFixture) -> None:
    draft = stored_draft()
    drafts = mocker.Mock()
    drafts.get_accessible_in = mocker.AsyncMock(return_value=draft)
    uow = mocker.MagicMock()
    uow.draft_schematics.list = mocker.AsyncMock(return_value=())
    uow.draft_schematics.analysis_for_draft = mocker.AsyncMock()
    scope = mocker.MagicMock()
    scope.__aenter__.return_value = uow
    service = partial(DraftSchematicService, drafts, mocker.Mock(), uow_factory=lambda: scope)
    with pytest.raises(NotFoundError):
        await service(actor=UserActor(account_id=42)).suggestions(draft.snapshot.id, uuid4())
    uow.draft_schematics.analysis_for_draft.assert_not_called()
    source = DraftSchematic(uuid4(), "private.schem", "a" * 64, 1, DraftSchematicState.READY, discarded=True)
    uow.draft_schematics.list.return_value = (source,)
    with pytest.raises(NotFoundError):
        await service(actor=UserActor(account_id=42)).suggestions(draft.snapshot.id, source.id)
    drafts.get_accessible_in.side_effect = DraftAccessDeniedError()
    with pytest.raises(DraftAccessDeniedError):
        await service(actor=UserActor(account_id=43)).suggestions(draft.snapshot.id, source.id)
    uow.draft_schematics.analysis_for_draft.assert_not_called()
