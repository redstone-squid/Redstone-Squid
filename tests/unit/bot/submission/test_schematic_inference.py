"""The /submit workspace can infer empty fields from its main schematic."""

from dataclasses import replace
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import anyio
import pytest

from squid.bot.submission.ui.drafts.files import FilesEditorScreen
from squid.core.records.application.preview import RecordPreview, RecordPreviews
from squid.core.schematics.domain.doors.detection import detect_cycle
from squid.core.submissions.application.intake import SuppliedAttachment
from squid.core.submissions.application.schematic_inference import (
    SchematicFieldSuggestion,
    SchematicSubmissionSuggestions,
)
from squid.core.submissions.application.schematics import DraftEvidence, DraftSchematicService
from squid.core.submissions.domain.intake import IntakeStatus
from squid.core.submissions.domain.schematics import DraftSchematic, DraftSchematicState
from squid_reactivity import transaction
from squid_ui.ext.discord.testing import stage
from squid_ui.testing import labels, render_tree, texts
from tests.unit.bot.submission.test_draft_editor import Intake, open_editor, setup
from tests.unit.schematics.fakes import make_analysis


async def test_submit_panel_infers_missing_values_without_overwriting_command_options() -> None:
    services, drafts = setup("door")
    drafts.current = replace(
        drafts.current, snapshot=replace(drafts.current.snapshot, answers={"display_name": "My title"})
    )
    source_id = uuid4()
    cast(Intake, services.submission_intake).files = (
        SuppliedAttachment(source_id, "door.schem", "schematic", IntakeStatus.READY),
    )
    schematics = Mock(spec=DraftSchematicService)
    schematics.list = AsyncMock(
        return_value=(DraftSchematic(source_id, "door.schem", "a" * 64, 1, DraftSchematicState.READY, primary=True),)
    )
    opened = {(x, y, z): "stone" for z in (0, 1) for x, y in ((-1, 0), (1, 0), (0, -1), (0, 1))}
    closed = opened | {(0, 0, 0): "glass", (0, 0, 1): "glass"}
    schematics.suggestions = AsyncMock(
        return_value=SchematicSubmissionSuggestions(
            source_id,
            DraftSchematicState.READY,
            0,
            door=detect_cycle(opened, closed, opened, {"stone", "glass"}),
            suggestions=(SchematicFieldSuggestion("capture_width", 5, "Measured bounds"),),
        )
    )
    records = Mock(spec=RecordPreviews)
    records.draft = AsyncMock(return_value=RecordPreview(1, datetime.now(UTC), (), ()))
    services = replace(services, submission_schematics=schematics, record_previews=records)
    schematics.evidence = AsyncMock(return_value=DraftEvidence(make_analysis().metrics, (17,), ()))
    editor = await open_editor(services, drafts)
    overview = render_tree(editor)
    summary = "\n".join(texts(overview))
    assert "Possible duplicate" in summary
    assert "#17" in summary
    assert "non-air blocks" in summary
    files = FilesEditorScreen(editor.workspace)
    assert "Infer from schematic" in labels(render_tree(files))
    async with stage(editor):
        editor.workspace.schematic_added.set()
        with anyio.fail_after(5):
            while editor.workspace.schematic_added.is_set() or editor.fill.reading:
                await anyio.sleep(0.01)
    assert drafts.current.snapshot.answers["display_name"] == "My title"
    assert drafts.current.snapshot.answers["capture_width"] == 5
    assert "opening_width" not in drafts.current.snapshot.answers
    report = editor.workspace.hallway_report
    assert report is not None
    assert report.name == f"hallways-{source_id}.json"
    assert "Hallway candidates and block coordinates" in labels(render_tree(files))
    assert len(editor.workspace.edits.undoable) == 1
    schematics.suggestions.assert_awaited_once_with(drafts.current.snapshot.id, source_id, empty_only=True)


@pytest.mark.parametrize("state", [DraftSchematicState.PENDING, DraftSchematicState.REJECTED])
async def test_unready_schematic_does_not_change_discord_answers(state: DraftSchematicState) -> None:
    services, drafts = setup()
    source_id = uuid4()
    schematics = Mock(spec=DraftSchematicService)
    schematics.list = AsyncMock(
        return_value=(DraftSchematic(source_id, "door.schem", "a" * 64, 1, state, primary=True),)
    )
    schematics.suggestions = AsyncMock(return_value=SchematicSubmissionSuggestions(source_id, state, 0))
    services = replace(services, submission_schematics=schematics)
    editor = await open_editor(services, drafts)
    with transaction() as tx:
        await editor.workspace.infer_schematic(tx)
    assert drafts.current.snapshot.answers == {}
    assert editor.workspace.notice
    assert not editor.workspace.edits.undoable


async def test_discord_suggestions_cannot_overwrite_an_intervening_edit() -> None:
    services, drafts = setup()
    source_id = uuid4()
    schematics = Mock(spec=DraftSchematicService)
    schematics.list = AsyncMock(
        return_value=(DraftSchematic(source_id, "door.schem", "a" * 64, 1, DraftSchematicState.READY),)
    )

    async def suggestions(
        *_args: object,
        empty_only: bool,
    ) -> SchematicSubmissionSuggestions:
        drafts.current = replace(
            drafts.current, snapshot=replace(drafts.current.snapshot, revision=1, answers={"display_name": "New title"})
        )
        return SchematicSubmissionSuggestions(
            source_id,
            DraftSchematicState.READY,
            0,
            suggestions=(SchematicFieldSuggestion("display_name", "Old title", "Embedded title"),),
        )

    schematics.suggestions = AsyncMock(side_effect=suggestions)
    editor = await open_editor(replace(services, submission_schematics=schematics), drafts)
    with transaction() as tx:
        await editor.workspace.infer_schematic(tx)
    assert drafts.current.snapshot.answers == {"display_name": "New title"}
    assert not editor.workspace.edits.undoable
    assert editor.workspace.notice
