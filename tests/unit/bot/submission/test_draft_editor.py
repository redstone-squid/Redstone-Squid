"""The private draft panel behind /build submit and /build drafts.

The panel uses the draft's pinned form schema, saves answers against the revision the submitter
was looking at, and shows each stage of the submission lifecycle. Section editors, the files
editor, and the preview are separate messages that share the panel's DraftWorkspace.
"""

import dataclasses
from dataclasses import replace
from pathlib import Path
from typing import Any, override
from unittest.mock import AsyncMock, Mock, create_autospec
from uuid import UUID, uuid4

import anyio
import pytest
from whenever import Instant

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.submission.ui.drafts import (
    BuildPreviewScreen,
    DraftEditorScreen,
    DraftEditorsScreen,
    DraftRecoveryScreen,
    FilesEditorScreen,
    Phase,
)
from squid.bot.submission.ui.sections import SectionEditorScreen, _DimensionsField, modal_chunks, present_chunk_form
from squid.core.accounts.application.services import AccountService
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.actors import Actor, UserActor
from squid.core.builds.application.input import parse_build_ticks
from squid.core.builds.domain.credits import Credit, CreditAttribution, CreditKind, CreditRole
from squid.core.builds.form import (
    CURRENT_SUBMISSION_SCHEMA,
    CURRENT_SUBMISSION_SCHEMA_REVISION,
    ChoiceOption,
    FormManifest,
    SubmissionOrigin,
    build_submission_manifest,
)
from squid.core.builds.models import Build, Door
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import (
    EditCommand,
    EditOutcome,
    EditReceipt,
    EditResult,
    EditValues,
    Revision,
    RevisionConflictError,
    require_revision,
)
from squid.core.errors import JSONValue
from squid.core.messages.domain import MessageSnapshot
from squid.core.submissions.application import (
    AppliedDraftChange,
    FinalizationJobSnapshot,
    FormOptionSet,
    StoredDraft,
    SubmissionDraftService,
    SubmissionFinalizationService,
    SubmissionFormService,
)
from squid.core.submissions.application.attachment_edits import DRAFT_ATTACHMENTS, AttachmentValues, FileMembership
from squid.core.submissions.application.attachment_uploads import DraftAttachmentUploads
from squid.core.submissions.application.drafts import DraftAccess
from squid.core.submissions.application.edits import draft_target
from squid.core.submissions.application.finalization import SubmissionRequestResult
from squid.core.submissions.application.intake import SubmissionAttachmentIntake, SuppliedAttachment
from squid.core.submissions.domain import DraftChange, DraftSnapshot, DraftStatus
from squid.core.submissions.domain.finalization import (
    FinalizationJobStatus,
    FinalizedBuild,
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
)
from squid.core.submissions.domain.intake import IntakeStatus
from squid.core.submissions.domain.source_files import SubmissionSourceFile
from squid.core.submissions.errors import DraftAccessDeniedError
from squid.core.tags.application import TagService
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from squid.runtime import BotApplication
from squid_reactivity import transaction
from squid_reactivity.topics import LocalTopicBus
from squid_ui.content.text import source_text
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.modal import build_form_modal
from squid_ui.ext.discord.testing import commit_render, payload_problems, stage
from squid_ui.interactions.forms import FormValueError
from squid_ui.testing import find, find_all, labels, texts
from tests.support.acting import ActorBound
from tests.support.discord import FakeClient
from tests.support.draft_edits import DraftEditRecorder
from tests.support.edits import bound_revisions
from tests.support.services import bot_application


class Drafts(ActorBound, SubmissionDraftService):
    """Apply changes through DraftSnapshot revision checks while keeping the snapshot in memory."""

    def __init__(self, draft: StoredDraft) -> None:
        self.current = draft
        self.actors: list[Actor] = []
        self.changes: list[DraftChange] = []
        self.required_actor: Actor | None = None

    @override
    async def open_editor(self, draft_id: UUID) -> StoredDraft:
        return await self.get_accessible(draft_id)

    @override
    async def get_accessible(
        self, draft_id: UUID, *, access: DraftAccess = DraftAccess.COLLABORATORS_OR_STAFF
    ) -> StoredDraft:
        actor = self.acting_actor()
        assert draft_id == self.current.snapshot.id
        if self.required_actor is not None and actor != self.required_actor:
            raise DraftAccessDeniedError
        self.actors.append(actor)
        return self.current

    @override
    async def apply_change(
        self, draft_id: UUID, change: DraftChange, *, locale: str | None, now: Instant | None = None
    ) -> AppliedDraftChange:
        actor = self.acting_actor()
        self.actors.append(actor)
        self.changes.append(change)
        self.current = replace(self.current, snapshot=self.current.snapshot.apply(change))
        return AppliedDraftChange(self.current)

    @override
    async def add_editor(self, draft_id: UUID, account_id: int) -> StoredDraft:
        self.current = replace(self.current, editor_account_ids=self.current.editor_account_ids | {account_id})
        return self.current

    @override
    async def remove_editor(self, draft_id: UUID, account_id: int) -> StoredDraft:
        self.current = replace(self.current, editor_account_ids=self.current.editor_account_ids - {account_id})
        return self.current


class Forms(SubmissionFormService):
    def __init__(self) -> None:
        pass

    @override
    async def manifest_revision(self, schema_id: str, revision: int, *, locale: str | None) -> FormManifest | None:
        return build_submission_manifest(revision=revision)

    @override
    async def options(self, source: str, category: str, *, locale: str | None) -> FormOptionSet:
        # Thirty versions force a second picker page; tag catalogues stay small.
        if source == "approved_source_versions":
            choices = tuple(ChoiceOption(f"Java 1.{minor}", f"Java 1.{minor}") for minor in range(30, 0, -1))
        elif source == "compatibility_servers":
            choices = ()
        elif source == "build_compatibility_versions":
            choices = (ChoiceOption("Java 1.21.0", "Java 1.21.0 (latest Java)"),)
        else:
            choices = (ChoiceOption("full_lamp", "Full Lamp"), ChoiceOption("funnel", "Funnel"))
        return FormOptionSet(source, category, 1, choices)


class Intake(SubmissionAttachmentIntake):
    def __init__(self) -> None:
        self.files: tuple[SuppliedAttachment, ...] = ()

    @override
    async def list(self, draft_id: UUID) -> tuple[SuppliedAttachment, ...]:
        return self.files

    @override
    async def get(self, draft_id: UUID, source_id: UUID) -> SuppliedAttachment:
        return next(file for file in self.files if file.id == source_id)


class Tags(TagService):
    def __init__(self) -> None:
        pass

    @override
    async def public_definitions(
        self, *, kind: TagSemanticKind | None = None, authority: TagAuthority | None = None, q: str = ""
    ) -> list[TagDefinition]:
        return [
            TagDefinition(
                id=1,
                stable_key="full_lamp",
                display_name="Full Lamp",
                authority=TagAuthority.OFFICIAL,
                semantic_kind=TagSemanticKind.PATTERN,
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
            )
        ]


class Finalization(SubmissionFinalizationService):
    def __init__(self) -> None:
        self.result: SubmissionRequestResult | None = None

    @override
    async def status(self, draft_id: UUID) -> SubmissionRequestResult | None:
        return self.result


def setup(
    category: str = "other", *, revision: int = CURRENT_SUBMISSION_SCHEMA_REVISION
) -> tuple[BotApplication, Drafts]:
    now = Instant.now()
    draft = StoredDraft(
        snapshot=DraftSnapshot(uuid4(), 7, CURRENT_SUBMISSION_SCHEMA, revision, category),
        origin=SubmissionOrigin.DISCORD,
        created_at=now,
        updated_at=now,
        expires_at=now.add(days=7, days_assumed_24h_ok=True),
    )
    drafts = Drafts(draft)
    application = bot_application(
        submission_drafts=drafts,
        edits=DraftEditRecorder(drafts),
        submission_forms=Forms(),
        submission_finalization=Finalization(),
        submission_intake=Intake(),
        tags=Tags(),
    )
    return application, drafts


async def open_editor(
    application: BotApplication, drafts: Drafts, actor: int = 7, *, render_card: Any = None
) -> DraftEditorScreen:
    editor = await DraftEditorScreen.load(
        FakeClient.serving(application),
        drafts.current.snapshot.id,
        resolve_actor=AsyncMock(return_value=UserActor(account_id=actor)),
        changes=LocalTopicBus().topic("submission_draft", str(drafts.current.snapshot.id)),
        render_card=render_card,
    )
    await editor.workspace.projection.reload()
    return editor


def rendered_text(screen: sd.Screen[Any]) -> str:
    return "\n".join(texts(screen.render()))


def press() -> Mock:
    return Mock(spec=sd.PressEvent, present_form=AsyncMock())


async def test_reopening_reads_saved_answers_and_pinned_manifest() -> None:
    application, drafts = setup()
    first = await open_editor(application, drafts)
    with transaction() as tx:
        await first.workspace.save_values(tx, {"display_name": "Saved name"})
    reopened = await open_editor(application, drafts)
    assert reopened.workspace is not first.workspace
    assert reopened.workspace.draft.snapshot.answers["display_name"] == "Saved name"
    assert reopened.workspace.manifest.revision == reopened.workspace.draft.snapshot.schema_revision
    assert "Build name: Saved name" in rendered_text(reopened)
    assert "Submit draft" in labels(reopened.render())


@pytest.mark.parametrize(
    "actor",
    [
        UserActor(account_id=99, discord_user_id=123, is_bot_owner=True),
        UserActor(account_id=99, discord_user_id=123, guild_id=456, discord_role_ids=frozenset({789})),
    ],
)
async def test_staff_authority_survives_open_refresh_save_and_submit(
    actor: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    application, drafts = setup()
    drafts.required_actor = actor
    resolve_actor = AsyncMock(return_value=actor)
    files = AsyncMock(return_value=())
    status = AsyncMock(return_value=None)
    submit = AsyncMock()
    monkeypatch.setattr(application.submission_intake, "list", files)
    monkeypatch.setattr(application.submission_finalization, "status", status)
    monkeypatch.setattr(application.submission_finalization, "submit", submit)
    draft_id = drafts.current.snapshot.id
    editor = await DraftEditorScreen.load(
        FakeClient.serving(application),
        draft_id,
        changes=LocalTopicBus().topic("submission_draft", str(draft_id)),
        resolve_actor=resolve_actor,
    )
    ws = editor.workspace
    await ws.projection.reload()
    assert await ws.may_edit()
    with transaction() as tx:
        await ws.save_values(tx, {"description": "Staff correction"})
    await ws.projection.reload()
    await ws.submit()

    assert ws.draft.snapshot.owner_account_id == 7
    assert drafts.actors
    assert all(seen == actor for seen in drafts.actors)
    assert drafts.changes[0].client_instance_id == "versioned-editor"
    for call in (*files.await_args_list, *status.await_args_list):
        assert call.args == (draft_id,)
    submit.assert_awaited_once_with(draft_id, locale=None)

    # The same open workspace must stop using staff authority after it is revoked.
    resolve_actor.return_value = UserActor(account_id=99, discord_user_id=123, guild_id=456)
    assert not await ws.may_edit()
    with pytest.raises(DraftAccessDeniedError):
        await ws.reload()
    revision = drafts.current.snapshot.revision
    with transaction() as tx:
        await ws.save_values(tx, {"description": "No longer authorized"})
    assert drafts.current.snapshot.revision == revision


async def test_undo_resolves_the_current_actor() -> None:
    application, drafts = setup()
    resolve_actor = AsyncMock(return_value=UserActor(account_id=7))
    editor = await DraftEditorScreen.load(
        FakeClient.serving(application),
        drafts.current.snapshot.id,
        changes=LocalTopicBus().topic("submission_draft", str(drafts.current.snapshot.id)),
        resolve_actor=resolve_actor,
    )
    await editor.workspace.projection.reload()
    with transaction() as tx:
        await editor.workspace.save_values(tx, {"description": "Correction"})
    resolve_actor.return_value = UserActor(account_id=99)
    drafts.actors.clear()
    with transaction():
        await editor.workspace.edits.undo()
    assert drafts.actors
    assert all(actor == UserActor(account_id=99) for actor in drafts.actors)
    assert "description" not in drafts.current.snapshot.answers


async def test_stale_modal_does_not_overwrite_a_newer_edit() -> None:
    application, drafts = setup()
    ws = (await open_editor(application, drafts)).workspace
    base_revision = ws.draft.snapshot.revision
    with transaction() as tx:
        await ws.save_values(tx, {"display_name": "Newer value"})
    with transaction() as tx:
        await ws.save_values(tx, {"display_name": "Stale modal"}, base_revision=base_revision)
    assert ws.draft.snapshot.answers["display_name"] == "Newer value"
    assert (
        source_text(ws.notice)
        == RevisionConflictError(Revision(draft_target(drafts.current.snapshot.id), 0), 1).public_detail()
    )


async def test_discord_drafts_do_not_ask_for_the_exported_version() -> None:
    application, drafts = setup()
    ws = (await open_editor(application, drafts)).workspace
    manifest_fields = {field.id for field in ws.manifest.fields_for("other")}
    assert {field.id for field in ws.fields} <= manifest_fields
    assert "source_version" not in {field.id for field in ws.fields}
    assert "rights_attestation" not in {field.id for field in ws.fields}


@pytest.mark.parametrize("category", ["door", "extender", "utility", "entrance", "other"])
async def test_overview_is_one_card_within_discord_limits(category: str) -> None:
    application, drafts = setup(category)
    editor = await open_editor(application, drafts, render_card=Mock())
    root = sd.MessageRoot(editor, access=sd.Owner(7), timeout=None)
    payload = commit_render(root).to_components()
    assert len(payload) == 1
    assert payload[0]["type"] == 17
    assert not payload_problems(payload)
    # Every section has its own Edit button, and the files row offers to add files.
    assert labels(editor.render()).count("Edit") == len(editor.workspace.sections)
    assert {"Add files", "Preview", "Submit draft"} <= set(labels(editor.render()))
    for section in editor.workspace.sections:
        for chunk in modal_chunks(section):
            event = press()
            await present_chunk_form(editor.workspace, chunk, event)
            modal = build_form_modal(event.present_form.call_args.args[0], on_submit=AsyncMock())
            assert 1 <= len(modal.children) <= 5


async def test_required_fields_are_counted_until_the_draft_is_ready() -> None:
    application, drafts = setup("door")
    editor = await open_editor(application, drafts)
    text = rendered_text(editor)
    assert "4 required fields are empty. Choose **Edit** under **Door type and size**" in text
    assert "Opening size: ⚠️ *Required*" in text
    assert "Build dimensions" not in text
    assert not find(editor.render(), sl.semantic.Action, key="submit").available

    with transaction() as tx:
        await editor.workspace.save_values(
            tx,
            {
                "credits": [{"name": "Alice"}],
                "compatibility": {"editions": [{"edition": "Java", "claims": []}]},
                "schematic_visibility": "reviewer_only",
                "opening_width": 2,
                "opening_height": 2,
                "door_orientation": "door",
            },
        )
    assert "Ready to submit." in rendered_text(editor)
    assert find(editor.render(), sl.semantic.Action, key="submit").available

    drafts.current = replace(
        drafts.current,
        snapshot=replace(drafts.current.snapshot, status=DraftStatus.NEEDS_ATTENTION),
        preparation_issues=(SubmissionAttentionIssue("schematic", SubmissionAttentionReason.SCHEMATIC_REQUIRED),),
    )
    await editor.workspace.reload()
    assert "Ready to submit" not in rendered_text(editor)
    assert "Submit again after resolving" in rendered_text(editor)


async def test_modal_sections_open_in_place_and_keep_the_overview() -> None:
    application, drafts = setup(revision=10)
    editor = await open_editor(application, drafts)
    async with stage(editor) as ui:
        first = await ui.press("dimensions_versions.edit", expect="form")
        stale = await ui.press("dimensions_versions.edit", expect="form")
        assert len(first.modal.children) == 2
        assert ui.query('TextInput[custom_id="capture_size"][required=false]', view=first.modal).exists()
        assert ui.query('TextInput[custom_id="version_compatibility"]', view=first.modal).exists()
        assert any("Name and credits" in text for text in ui.texts())

        await first.submit({"capture_size": "3x4x5"})
        assert any("Build dimensions: 3 x 4 x 5" in text for text in ui.texts())

        await stale.submit({"capture_size": "9x9x9"})
        assert any("Build dimensions: 3 x 4 x 5" in text for text in ui.texts())
    answers = drafts.current.snapshot.answers
    assert (answers["capture_width"], answers["capture_height"], answers["capture_depth"]) == (3, 4, 5)
    assert len(drafts.changes) == 1


async def test_compatibility_editor_can_remove_java_without_picking_a_bedrock_release() -> None:
    application, drafts = setup()
    editor = await open_editor(application, drafts)
    child = SectionEditorScreen(editor.workspace, "versions")
    async with stage(child) as ui:
        await ui.select("editions", ["Bedrock"])
        assert any("Bedrock · Release unknown" in text for text in ui.texts())
    assert drafts.current.snapshot.answers["compatibility"] == {"editions": [{"edition": "Bedrock", "claims": []}]}


async def test_a_retired_server_can_be_cleared_from_the_draft() -> None:
    application, drafts = setup()
    drafts.current = replace(
        drafts.current,
        snapshot=replace(drafts.current.snapshot, answers={"tested_server": "server-only:old:Java 1.21.4"}),
    )
    editor = await open_editor(application, drafts)
    child = SectionEditorScreen(editor.workspace, "versions")
    async with stage(child) as ui:
        await ui.press("remove_server")
        assert drafts.current.snapshot.answers.get("tested_server") is None
        assert not any("Tested on server" in text for text in ui.texts())


async def test_compatibility_editor_adds_a_closed_release_range() -> None:
    application, drafts = setup()
    editor = await open_editor(application, drafts)
    await editor.workspace.load_options(editor.workspace.fields)
    child = SectionEditorScreen(editor.workspace, "versions")
    async with stage(child) as ui:
        modal = await ui.press("add_Java", expect="form")
        await modal.submit({"kind": ["between"], "first": "1.20.0", "last": "1.21.0", "exclude": ["include"]})
        assert any("1.20.0" in text and "1.21.0" in text for text in ui.texts())
        await ui.select("remove_Java", ["0"])
    assert drafts.current.snapshot.answers["compatibility"] == {"editions": [{"edition": "Java", "claims": []}]}


async def test_a_choice_in_an_editor_message_redraws_the_panel() -> None:
    application, drafts = setup("door")
    editor = await open_editor(application, drafts)
    panel = sd.MessageRoot(editor, access=sd.Owner(7), timeout=None)
    commit_render(panel)
    child = SectionEditorScreen(editor.workspace, "patterns")
    commit_render(sd.MessageRoot(child, access=sd.Owner(7), timeout=None))

    assert not panel.runtime.dirty

    with transaction() as tx:
        await child._select_value("patterns", Mock(spec=sl.ChoiceEvent, transaction=tx, selected=("full_lamp",)))

    # The save went through the shared workspace, so the panel's message is scheduled to redraw.
    assert panel.runtime.dirty
    assert editor.workspace.draft.snapshot.answers["patterns"] == ["full_lamp"]
    assert "Patterns: Full Lamp" in str(commit_render(panel).to_components())


async def test_door_size_may_omit_depth_but_not_width() -> None:
    application, drafts = setup("door")
    editor = await open_editor(application, drafts)
    # Other sizes need their own message, so the door's size has its own editor message.
    async with stage(SectionEditorScreen(editor.workspace, "door_geometry")) as ui:
        assert "**Other sizes:** Built at one size" in ui.texts()
        form = await ui.press("form_door_geometry_0", expect="form")
        await form.submit({"opening_size": "2 x 3", "door_orientation": "door"})
        assert "opening_depth" not in drafts.current.snapshot.answers
        assert any("Opening size: 2 x 3 x ?" in text for text in ui.texts())
        assert not any("Opening size: 2 x 3 x ? —" in text for text in ui.texts())

        form = await ui.press("form_door_geometry_0", expect="form")
        await form.submit({"opening_size": "? x 3", "door_orientation": "door"})
        assert any("Opening size: ? x 3 x ? — ⚠️" in text for text in ui.texts())


def test_size_input_rejects_text_that_is_not_a_size() -> None:
    field = _DimensionsField(key="capture_size", label="Build dimensions", required=True)
    assert field.parse(" 5x7x4 ") == "5x7x4"
    assert field.parse("5*7") == "5*7"
    with pytest.raises(FormValueError):
        field.parse("five by seven")


@pytest.mark.parametrize(("text", "ticks"), [("30gt", 30), ("15rt", 30), ("1.5s", 30), ("3 redstone ticks", 6)])
def test_timings_accept_explicit_units(text: str, ticks: int) -> None:
    assert parse_build_ticks(text) == ticks


@pytest.mark.parametrize("text", ["30", "1.5", "soon", "-2s", "0.1gt", "1.5t", "0.055s", "1m 0.055s"])
def test_timings_reject_missing_units_and_nonsense(text: str) -> None:
    with pytest.raises(ValueError, match=r"unit|such as"):
        parse_build_ticks(text)


async def test_saved_ticks_show_as_seconds_and_prefill_the_modal_losslessly() -> None:
    application, drafts = setup("door")
    editor = await open_editor(application, drafts)
    with transaction() as tx:
        await editor.workspace.save_values(tx, {"opening_time": 7})
    assert "Opening time: 0.35s" in rendered_text(editor)
    # Six timings take two modals, so the section has its own editor message.
    async with stage(SectionEditorScreen(editor.workspace, "door_timing")) as ui:
        form = await ui.press("form_door_timing_0", expect="form")
        assert ui.query('TextInput[custom_id="opening_time"][default="0.35s"]', view=form.modal).exists()
    assert parse_build_ticks("0.35s") == 7


async def test_public_visibility_reveals_required_license_and_permission() -> None:
    application, drafts = setup()
    ws = (await open_editor(application, drafts)).workspace
    rights = ws.section("publishing")
    assert rights is not None
    assert [field.id for field in rights.fields] == ["schematic_visibility"]
    with transaction() as tx:
        await ws.save_values(tx, {"schematic_visibility": "public_download"})
    rights = ws.section("publishing")
    assert rights is not None
    assert [field.id for field in rights.fields] == [
        "schematic_visibility",
        "schematic_license",
        "rights_attestation",
    ]


async def test_picker_opens_on_the_page_containing_the_current_choice() -> None:
    application, drafts = setup()
    # Capture clients are still asked for the exported version, which is a catalogue field.
    drafts.current = replace(drafts.current, origin=SubmissionOrigin.FABRIC)
    editor = await open_editor(application, drafts)
    # The stub catalogue lists Java 1.30 down to 1.1, so 1.2 is in the second page.
    with transaction() as tx:
        await editor.workspace.save_values(tx, {"source_version": "Java 1.2"})
    child = SectionEditorScreen(editor.workspace, "versions")
    async with stage(child) as ui:
        text = "\n".join(ui.texts())
        assert "Choices on other pages are kept" not in text
        menu = ui.control("pick_source_version").payload
        assert [option["label"] for option in menu["options"] if option.get("default")] == ["Java 1.2"]
        await ui.select("pick_source_version", ["Java 1.1"])
        assert editor.workspace.draft.snapshot.answers["source_version"] == "Java 1.1"
        assert "Minecraft version: Java 1.1" in rendered_text(editor)


async def test_files_are_listed_with_a_status_only_when_they_need_attention() -> None:
    application, drafts = setup()
    intake = application.submission_intake
    assert isinstance(intake, Intake)
    intake.files = (
        SuppliedAttachment(uuid4(), "door.litematic", "schematic", IntakeStatus.READY),
        SuppliedAttachment(uuid4(), "clip.mp4", "video", IntakeStatus.FAILED),
        SuppliedAttachment(uuid4(), "old.png", "image", IntakeStatus.DISCARDED),
    )
    editor = await open_editor(application, drafts)
    text = rendered_text(editor)
    assert "**door.litematic** · Schematic\n" in text
    assert "**clip.mp4** · Video · ⚠️ Upload failed" in text
    assert "old" not in text

    files = FilesEditorScreen(editor.workspace)
    await files._select_file(Mock(spec=sl.ChoiceEvent, selected=(str(intake.files[0].id),)))
    assert {"Replace", "Remove", "Add files", "Done"} <= set(labels(files.render()))
    assert "Use as main schematic" not in labels(files.render())


async def test_draft_file_manager_pages_large_intakes_with_their_actions() -> None:
    application, drafts = setup()
    intake = application.submission_intake
    assert isinstance(intake, Intake)
    intake.files = tuple(
        SuppliedAttachment(uuid4(), f"{i:02}-{'x' * 180}.png", "image", IntakeStatus.FAILED) for i in range(26)
    )
    editor = await open_editor(application, drafts)
    async with stage(editor) as overview:
        overview.assert_within_limits()
    async with stage(FilesEditorScreen(editor.workspace)) as ui:
        for _ in range(5):
            await ui.press(selector='Button[label="Next"]')
        await ui.select("file-25", [str(intake.files[-1].id)])
        ui.control("remove_file")
        await ui.press(selector='Button[label="Previous"]')
        assert not any("remove_file" in key for key in ui.root.snapshot().handler_keys)
        ui.assert_within_limits()


async def test_editor_messages_lock_once_the_draft_is_submitted() -> None:
    application, drafts = setup("door")
    editor = await open_editor(application, drafts)
    child = SectionEditorScreen(editor.workspace, "patterns")
    drafts.current = replace(drafts.current, snapshot=replace(drafts.current.snapshot, status=DraftStatus.PROCESSING))
    await editor.workspace.reload()
    assert "can no longer be edited" in rendered_text(child)
    assert not labels(child.render())


async def test_door_editor_pages_after_adding_a_schematic() -> None:
    application, drafts = setup("door")
    intake = application.submission_intake
    assert isinstance(intake, Intake)
    intake.files = (SuppliedAttachment(uuid4(), "door.litematic", "schematic", IntakeStatus.READY),)
    editor = await open_editor(application, drafts, render_card=Mock(return_value=sl.paragraph("Preview card")))
    with transaction() as tx:
        await editor.workspace.save_values(tx, {"display_name": "Door at spawn"})

    async with stage(editor) as ui:
        ui.control("preview")
        ui.control("submit")
        ui.control("edit-undo")
        assert any("Door type and size" in text for text in ui.texts())
        await ui.press(selector='Button[label="Next"]')
        assert any("door.litematic" in text for text in ui.texts())
        ui.control("edit_files")
        ui.control("infer_schematic")
        ui.control("preview")
        ui.control("submit")
        ui.control("edit-undo")
        ui.assert_within_limits()


async def test_preview_draws_partial_facts_and_updates_as_they_are_filled() -> None:
    application, drafts = setup("door")
    source = MessageSnapshot(id=3, guild_id=1, channel_id=2, content="How the door works")
    drafts.current = replace(drafts.current, source_messages=(source,))
    drawn: list[Build] = []

    def render_card(build: Build) -> Any:
        drawn.append(build)
        return sl.paragraph("card")

    editor = await open_editor(application, drafts, render_card=render_card)
    preview = BuildPreviewScreen(editor.workspace)
    await preview.card.reload()
    assert "card" in rendered_text(preview)
    assert isinstance(drawn[-1], Door)
    assert drawn[-1].orientation is None
    assert drawn[-1].source_messages == (source,)

    with transaction() as tx:
        await editor.workspace.save_values(
            tx, {"opening_width": 2, "opening_height": 3, "door_orientation": "trapdoor", "patterns": ["full_lamp"]}
        )
    await preview.card.reload()
    assert "card" in rendered_text(preview)
    assert drawn[-1].patterns == ["Full Lamp"]
    assert drawn[-1].id is None


async def test_failed_first_projection_can_reopen_by_draft_id(monkeypatch: pytest.MonkeyPatch) -> None:
    application, drafts = setup()
    editor = await DraftEditorScreen.load(
        FakeClient.serving(application),
        drafts.current.snapshot.id,
        resolve_actor=AsyncMock(return_value=UserActor(account_id=7)),
        changes=LocalTopicBus().topic("submission_draft", str(drafts.current.snapshot.id)),
    )
    editor.workspace._seed = None
    monkeypatch.setattr(drafts, "get_accessible", AsyncMock(side_effect=RuntimeError("offline")))
    async with stage(editor) as ui:
        assert "Could not load your draft." in " ".join(ui.texts())
        assert ui.query('Button[label="Reopen draft"][disabled=false]').exists()


async def test_preview_distinguishes_empty_failed_and_stale_cards() -> None:
    application, drafts = setup()
    editor = await open_editor(application, drafts)
    preview = BuildPreviewScreen(editor.workspace)
    assert "Drawing the preview" in rendered_text(preview)
    await preview.card.reload()
    assert "No preview is available yet." in rendered_text(preview)

    draw = Mock(side_effect=[RuntimeError("offline"), sl.paragraph("First card"), RuntimeError("offline")])
    editor.workspace.render_card = draw
    async with stage(preview) as ui:
        await preview.card.reload()
        await ui.root.refresh()
        assert "The preview could not be drawn." in ui.texts()
        await preview.card.reload()
        await ui.root.refresh()
        assert "First card" in ui.texts()
        await preview.card.reload()
        await ui.root.refresh()
        assert "Showing the previous card." in " ".join(ui.texts())
        assert "First card" in ui.texts()
        ui.assert_within_limits()


async def test_live_projection_moves_from_creating_to_done() -> None:
    application, drafts = setup()
    finalization = application.submission_finalization
    assert isinstance(finalization, Finalization)
    editor = await open_editor(application, drafts)
    drafts.current = replace(drafts.current, snapshot=replace(drafts.current.snapshot, status=DraftStatus.PROCESSING))
    await editor.workspace.projection.reload()
    initial_phase = editor.workspace.phase
    assert initial_phase is Phase.CREATING
    assert "Creating your build" in rendered_text(editor)
    assert "Submit draft" not in labels(editor.render())
    assert "Edit" not in labels(editor.render())

    drafts.current = replace(drafts.current, snapshot=replace(drafts.current.snapshot, status=DraftStatus.SUBMITTED))
    finalization.result = FinalizationJobSnapshot(
        uuid4(),
        drafts.current.snapshot.id,
        1,
        FinalizationJobStatus.COMPLETED,
        1,
        Instant.now(),
        result=FinalizedBuild(42),
    )
    await editor.workspace.reload()
    assert editor.workspace.phase is Phase.DONE
    assert "saved as **#42**" in rendered_text(editor)
    (button,) = find_all(editor.render(), sl.semantic.RoutedAction)
    assert button.route_id == "ui:/builds/42/edit"


async def test_needs_changes_lists_issues_the_submitter_can_act_on() -> None:
    application, drafts = setup()
    drafts.current = replace(
        drafts.current,
        snapshot=replace(drafts.current.snapshot, status=DraftStatus.NEEDS_ATTENTION),
        preparation_issues=(
            SubmissionAttentionIssue("credits", SubmissionAttentionReason.TOO_SHORT),
            SubmissionAttentionIssue("schematic", SubmissionAttentionReason.SCHEMATIC_PRIMARY_REQUIRED),
        ),
    )
    editor = await open_editor(application, drafts)
    assert editor.workspace.phase is Phase.NEEDS_CHANGES
    text = rendered_text(editor)
    assert "- Credits: Too short" in text
    assert "Choose the main one under **Files**" in text
    assert "Submit draft" in labels(editor.render())


async def test_waiting_for_files_hides_processing_issues_and_submit() -> None:
    application, drafts = setup()
    drafts.current = replace(
        drafts.current,
        snapshot=replace(drafts.current.snapshot, status=DraftStatus.NEEDS_ATTENTION),
        preparation_issues=(SubmissionAttentionIssue("schematic", SubmissionAttentionReason.SCHEMATIC_PROCESSING),),
        preparation_retry_at=Instant.now(),
    )
    editor = await open_editor(application, drafts)
    assert editor.workspace.phase is Phase.WAITING_FOR_FILES
    text = rendered_text(editor)
    assert "Waiting for your files" in text
    assert "still being processed" not in text
    assert "Refresh" in labels(editor.render())
    assert "Submit draft" not in labels(editor.render())


async def test_pressing_edit_on_a_catalogue_section_opens_a_second_message() -> None:
    application, drafts = setup("door")
    editor = await open_editor(application, drafts)
    async with sd.testing.stage(editor) as ui:
        harness = await ui.press("patterns.edit")

        (child_root,) = ui.root._lifetime.roots()
        child = child_root.component
        assert isinstance(child, SectionEditorScreen)
        assert child.workspace is editor.workspace
        # The child was sent as its own message; the panel kept its overview.
        harness.response.send_message.assert_awaited_once()
        assert harness.response.send_message.await_args is not None
        assert harness.response.send_message.await_args.kwargs["ephemeral"] is True
        harness.response.edit_message.assert_not_awaited()
        assert any("**Name and credits**" in text for text in ui.texts())
        assert any("**Patterns**" in text for text in ui.texts())


async def test_changes_made_elsewhere_redraw_the_panel_message() -> None:
    # Editor messages and the finalization worker change the draft without touching the panel,
    # so the panel must be scheduled to redraw rather than wait for its next interaction.
    application, drafts = setup("door")
    editor = await open_editor(application, drafts)
    async with sd.testing.stage(editor) as ui:
        with transaction() as tx:
            await editor.workspace.save_values(tx, {"display_name": "Changed elsewhere"})
        assert isinstance(ui.root.scheduler, MessageRootScheduler)
        with anyio.fail_after(2):
            await ui.root.scheduler.wait_idle()

        ui.interaction.edit_original_response.assert_awaited_once()
        assert any("Build name: Changed elsewhere" in text for text in ui.texts())


async def test_opening_another_editor_closes_the_first() -> None:
    application, drafts = setup("door")
    editor = await open_editor(application, drafts)
    async with sd.testing.stage(editor) as ui:
        await ui.press("patterns.edit")
        (first,) = ui.root._lifetime.roots()
        await ui.press("tags.edit")

        with anyio.fail_after(2):
            await first.wait()
        (second_root,) = ui.root._lifetime.roots()
        second = second_root.component
        assert isinstance(second, SectionEditorScreen)
        assert second.section_id == "tags"
        assert isinstance(first.component, SectionEditorScreen)
        assert rendered_text(first.component) == "Done. You can dismiss this message."


async def test_an_expired_panel_offers_to_reopen_the_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    application, drafts = setup("door")
    editor = await open_editor(application, drafts)
    monkeypatch.setattr(DraftEditorScreen, "expired", property(lambda self: True))

    assert rendered_text(editor) == "This panel has closed. Your answers are saved."
    (reopen,) = find_all(editor.render(), sl.semantic.RoutedAction)
    assert reopen.route_id == f"ui:/drafts/{drafts.current.snapshot.id}"


async def test_answer_history_reverses_saved_values_without_reverting_other_fields() -> None:
    application, drafts = setup()
    editor = await open_editor(application, drafts)
    with transaction() as tx:
        await editor.workspace.save_values(tx, {"display_name": "Saved name"})
    assert len(editor.workspace.edits.undoable) == 1
    assert await editor.workspace.edits.undo() is not None
    assert drafts.current.snapshot.answers.get("display_name") is None
    assert await editor.workspace.edits.redo() is not None
    assert drafts.current.snapshot.answers["display_name"] == "Saved name"


class FileActionIntake(ActorBound, Intake):
    def __init__(self) -> None:
        super().__init__()
        self.registered: list[tuple[UUID, Actor, UUID, bytes]] = []
        self.failed: list[tuple[UUID, Actor, UUID]] = []

    @override
    def max_file_bytes(self, filename: str, content_type: str | None) -> int:
        return 8

    @override
    async def reserve(
        self, draft_id: UUID, source_id: UUID, filename: str, content_type: str | None
    ) -> SuppliedAttachment:
        return next(file for file in self.files if file.id == source_id)

    @override
    async def register_file(self, draft_id: UUID, source_id: UUID, path: Path, content_type: str | None) -> None:
        actor = self.acting_actor()
        self.registered.append((draft_id, actor, source_id, path.read_bytes()))

    @override
    async def fail(self, draft_id: UUID, source_id: UUID) -> None:
        actor = self.acting_actor()
        self.failed.append((draft_id, actor, source_id))


class AttachmentEditRecorder(ActorBound, EditRunner):
    def __init__(self, drafts: Drafts) -> None:
        self.drafts = drafts
        self.commands: list[tuple[EditCommand, Actor]] = []

    @override
    async def execute(self, command: EditCommand) -> EditResult:
        actor = self.acting_actor()
        assert command.kind == DRAFT_ATTACHMENTS
        (expected,) = bound_revisions(command)
        current = await self.drafts.get_accessible(UUID(expected.target.key))
        require_revision(expected, current.snapshot.revision)
        self.commands.append((command, actor))
        snapshot = replace(current.snapshot, revision=expected.value + 1)
        self.drafts.current = replace(current, snapshot=snapshot)
        revisions = (Revision(expected.target, snapshot.revision),)
        return EditResult(
            EditOutcome(command.operation_id, actor.key, command.fingerprint, revisions, changed=True, final=False),
            EditReceipt(command, EditValues.of({}), command.values, revisions),
        )


@pytest.mark.parametrize("operation", ["add", "replace", "use", "failed-add", "failed-replace"])
async def test_file_actions_refresh_staff_authority(operation: str) -> None:
    application, drafts = setup()
    intake, edits = FileActionIntake(), AttachmentEditRecorder(drafts)
    uploads = AsyncMock(spec=DraftAttachmentUploads)

    def stage_swap(
        draft_id: UUID, original: UUID, source_id: UUID, filename: str, mime: str, *, revision: int
    ) -> EditCommand:
        values = AttachmentValues(
            files=(
                FileMembership(source_id=original, present=False),
                FileMembership(source_id=source_id, present=True, filename=filename, kind="image"),
            )
        )
        return EditCommand(DRAFT_ATTACHMENTS, (Revision(draft_target(draft_id), revision),), values.edit_values())

    uploads.stage_replacement.side_effect = stage_swap
    application = replace(application, submission_uploads=uploads, submission_intake=intake, edits=edits)
    owner = UserActor(account_id=7)
    staff = UserActor(account_id=99, discord_user_id=123, guild_id=456, discord_role_ids=frozenset({789}))
    resolve_actor = AsyncMock(return_value=owner)
    draft_id = drafts.current.snapshot.id
    ws = (
        await DraftEditorScreen.load(
            FakeClient.serving(application),
            draft_id,
            changes=LocalTopicBus().topic("submission_draft", str(draft_id)),
            resolve_actor=resolve_actor,
        )
    ).workspace
    revision = ws.revision
    resolve_actor.return_value = staff
    drafts.required_actor = staff

    async def download() -> bytes:
        if operation.startswith("failed-"):
            raise OSError("download failed")
        return b"file"

    file_id = uuid4()
    uploaded = sl.forms.UploadedFile("file.png", "image/png", 4, "", download)
    if operation == "use":
        # An oversized retained file fails before a CDN request is needed.
        retained = SubmissionSourceFile(file_id, "file.png", "image/png", "https://cdn.discordapp.com/file.png", 9)
        intake.files = (SuppliedAttachment(file_id, "file.png", "image", IntakeStatus.PENDING, retained),)
        await ws.use_file(file_id)
        assert intake.failed == [(draft_id, staff, file_id)]
        assert not intake.registered
        assert not edits.commands
        uploads.stage.assert_not_awaited()
        return

    replacement = None
    if operation in {"add", "failed-add"}:
        await ws.add_files((uploaded,))
    else:
        replacement = await ws.replace_file(file_id, uploaded)

    if operation in {"add", "failed-add"}:
        uploads.stage.assert_awaited_once()
        staged_draft, staged_revision, (membership,) = uploads.stage.await_args.args
        assert (staged_draft, staged_revision) == (draft_id, revision)
        source_id = membership.source_id
    else:
        uploads.stage_replacement.assert_awaited_once()
        staged_draft, original, source_id, filename, mime = uploads.stage_replacement.await_args.args
        assert (staged_draft, original, filename, mime) == (draft_id, file_id, uploaded.name, uploaded.media_type)
        assert uploads.stage_replacement.await_args.kwargs == {"revision": revision}
    if operation == "failed-replace":
        assert replacement is None
        assert not edits.commands
        assert not intake.registered
        assert not intake.failed
        return

    ((command, edit_actor),) = edits.commands
    assert edit_actor == staff
    assert command.expected == (Revision(draft_target(draft_id), revision),)
    values = AttachmentValues.model_validate_json(command.values.encoded)
    assert [(file.source_id, file.present) for file in values.files] == (
        [(file_id, False), (source_id, True)] if operation == "replace" else [(source_id, True)]
    )
    if operation == "replace":
        assert replacement == source_id
    if operation == "failed-add":
        assert intake.failed == [(draft_id, staff, source_id)]
        assert not intake.registered
    else:
        assert intake.registered == [(draft_id, staff, source_id, b"file")]
        assert not intake.failed


async def test_draft_modal_retains_saved_links_beyond_discords_prefill_limit() -> None:
    application, drafts = setup()
    links: list[JSONValue] = [{"url": f"https://example.com/{i}/{'x' * 200}", "kind": "video"} for i in range(25)]
    drafts.current = replace(drafts.current, snapshot=replace(drafts.current.snapshot, answers={"links": links}))
    ws = (await open_editor(application, drafts)).workspace
    section = ws.section("links_location")
    assert section is not None
    chunk = next(chunk for chunk in modal_chunks(section) if any(field.id == "links" for field in chunk.fields))
    event = press()
    await present_chunk_form(ws, chunk, event)
    form = event.present_form.call_args.args[0]
    entry = next(entry for entry in form.items if entry.key == "links")
    assert len(entry.default) == 4000
    parsed = await form.evaluate({"links": entry.default})
    with transaction() as tx:
        await event.present_form.call_args.kwargs["on_submit"](
            Mock(values=parsed.values, attempted=parsed.attempted, transaction=tx)
        )
    assert drafts.current.snapshot.answers["links"] == links


async def test_empty_catalogue_search_can_be_cleared_without_losing_selections() -> None:
    ws = (await open_editor(*setup())).workspace
    async with stage(SectionEditorScreen(ws, "tags")) as ui:
        await ui.select("pick_restrictions", ["funnel"])
        form = await ui.press("search_restrictions", expect="form")
        await form.submit({"query": "no-such-tag"})
        assert any("No matching choices" in text for text in ui.texts())

        await ui.press("clear_restrictions")
        options = ui.control("pick_restrictions").payload["options"]
        assert {option["value"] for option in options} == {"funnel", "full_lamp"}
        assert [option["value"] for option in options if option.get("default")] == ["funnel"]
        assert not ui.query('Button[label="Clear search"]').exists()


async def test_catalogue_search_keeps_selections_outside_the_results() -> None:
    application, drafts = setup()
    editor = await open_editor(application, drafts)
    ws = editor.workspace
    with transaction() as tx:
        await ws.save_values(tx, {"restrictions": ["funnel"]})
    child = SectionEditorScreen(ws, "tags")
    async with stage(child) as ui:
        form = await ui.press("search_restrictions", expect="form")
        await form.submit({"query": "lamp"})
        await ui.select("pick_restrictions", ["full_lamp"])
        assert ws.stored_answers["restrictions"] == ["funnel", "full_lamp"]
        await ui.select("pick_restrictions", [])
        assert ws.stored_answers["restrictions"] == ["funnel"]
        form = await ui.press("search_restrictions", expect="form")
        await form.submit({"query": "absent-tag"})
        assert any("No matching choices. Clear the search to see all choices." in text for text in ui.texts())


async def test_credit_row_edit_keeps_provider_identity_and_evidence() -> None:
    application, drafts = setup()
    editor = await open_editor(application, drafts)
    ws = editor.workspace
    original = Credit(
        name="Old display",
        kind=CreditKind.DISCORD,
        username="handle",
        subject="123",
        attribution=CreditAttribution.CONFIRMED,
        source_message_id=456,
    )
    with transaction() as tx:
        await ws.save_values(tx, {"credits": [original.to_json()]})
    child = SectionEditorScreen(ws, "identity")
    revision = ws.revision
    async with stage(child) as ui:
        form = await ui.press("edit-0", expect="form")
        await form.submit({"name": "New display", "role": ["designer"]})
    assert ws.stored_answers["credits"] == [replace(original, name="New display", role=CreditRole.DESIGNER).to_json()]
    assert drafts.changes[-1].base_revision == revision


@pytest.mark.parametrize(
    ("kind", "reference", "subject", "username"),
    [
        ("minecraft_java", "12345678123456781234567812345678", "12345678-1234-5678-1234-567812345678", None),
        ("minecraft_bedrock", "123456789", "123456789", None),
        ("discord", "123456789", "123456789", None),
        ("discord_username", "@builder", None, "builder"),
    ],
)
async def test_credit_reference_form_preserves_existing_evidence(
    kind: str,
    reference: str,
    subject: str | None,
    username: str | None,
) -> None:
    application, drafts = setup()
    editor = await open_editor(application, drafts)
    ws = editor.workspace
    existing = Credit(name="Existing", kind=CreditKind.DISCORD, subject="456", attribution=CreditAttribution.CONFIRMED)
    with transaction() as tx:
        await ws.save_values(tx, {"credits": [existing.to_json()]})
    revision = ws.revision
    child = SectionEditorScreen(ws, "identity")
    async with stage(child) as ui:
        assert "Advanced credit lines" not in ui.texts()
        form = await ui.press("identity-reference", expect="form")
        await form.submit({"kind": [kind], "reference": reference, "name": "New builder", "role": ["designer"]})
    expected = Credit(
        kind=CreditKind.DISCORD if kind == "discord_username" else CreditKind(kind),
        name="New builder",
        subject=subject,
        username=username,
        role=CreditRole.DESIGNER,
    )
    assert ws.stored_answers["credits"] == [existing.to_json(), expected.to_json()]
    assert drafts.changes[-1].base_revision == revision


async def test_credit_editor_pages_and_edits_rows_beyond_the_first_window() -> None:
    application, drafts = setup()
    editor = await open_editor(application, drafts)
    ws = editor.workspace
    credits = tuple(Credit(name=f"Builder {i}", kind=CreditKind.NAME) for i in range(7))
    with transaction() as tx:
        await ws.save_values(tx, {"credits": [credit.to_json() for credit in credits]})
    child = SectionEditorScreen(ws, "identity")
    async with stage(child) as ui:
        ui.control("edit-0")
        await ui.press(selector='Button[label="Next"]')
        form = await ui.press("edit-5", expect="form")
        await form.submit({"name": "Updated builder", "role": ["designer"]})
        saved = ws.stored_answers["credits"]
        assert isinstance(saved, list)
        assert saved[5] == replace(credits[5], name="Updated builder", role=CreditRole.DESIGNER).to_json()
        assert saved[0] == credits[0].to_json()
        ui.assert_within_limits()


async def test_catalogue_picker_keeps_selection_across_menus() -> None:
    application, drafts = setup()
    editor = await open_editor(application, drafts)
    ws = editor.workspace
    field = next(field for field in ws.fields if field.id == "restrictions")
    assert field.option_source is not None
    options = tuple(ChoiceOption(f"restriction-{i}", f"Restriction {i}") for i in range(31))
    ws.option_sets = {**ws.option_sets, field.option_source: options}
    child = SectionEditorScreen(ws, "tags")
    async with stage(child) as ui:
        await ui.select("pick_restrictions", ["restriction-0"])
        assert "Choices on other pages are kept" in "\n".join(ui.texts())
        await ui.press(selector='Button[label="Next"]')
        await ui.select("pick_restrictions", ["restriction-30"])
        assert ws.stored_answers["restrictions"] == ["restriction-0", "restriction-30"]
        await ui.select("pick_restrictions", [])
        assert ws.stored_answers["restrictions"] == ["restriction-0"]
        for _ in range(2):
            form = await ui.press("search_restrictions", expect="form")
            await form.submit({"query": ""})
            assert ui.control("pick_restrictions").payload["options"][0]["value"] == "restriction-0"
            assert not ui.root.presentation.pending_reveals
            await ui.press(selector='Button[label="Next"]')
        ui.assert_within_limits()


def with_accounts(application: BotApplication, *discord_ids: tuple[int, int]) -> BotApplication:
    """Give each account ID a Discord identity so the editors message can mention it."""
    accounts = create_autospec(AccountService, instance=True)
    accounts.get_accounts.return_value = {
        account_id: Account(
            id=account_id, identities=(AccountIdentity.for_provider(IdentityProvider.DISCORD, str(discord_id)),)
        )
        for account_id, discord_id in discord_ids
    }
    accounts.get_or_create_identity.return_value = Account(id=9)
    return dataclasses.replace(application, accounts=accounts)


async def test_editors_change_answers_but_cannot_submit() -> None:
    application, drafts = setup()
    drafts.current = replace(drafts.current, editor_account_ids=frozenset({8}))
    owner = await open_editor(application, drafts)
    editor = await open_editor(application, drafts, actor=8)

    assert "The owner submits it." in rendered_text(editor)
    assert "Submit draft" not in rendered_text(editor)
    assert find(owner.render(), sl.semantic.Action, key="submit")
    assert not find_all(editor.render(), sl.semantic.Action, key="submit")
    assert find(editor.render(), sl.semantic.Action, key="editors")


async def test_owner_invites_and_removes_editors() -> None:
    application, drafts = setup()
    application = with_accounts(application, (7, 111), (9, 333))
    editor = await open_editor(application, drafts)
    screen = DraftEditorsScreen(editor.workspace)

    await editor.workspace.add_editor(333)
    await screen.load_names()
    async with stage(screen) as ui:
        assert any("<@333>" in text for text in ui.texts())
        assert any("<@111>" in text for text in ui.texts())
        await ui.press("remove-9")
        assert "Nobody else can edit this draft yet." in ui.texts()

    assert drafts.current.editor_account_ids == frozenset()


async def test_an_editor_can_leave_the_draft() -> None:
    application, drafts = setup()
    application = with_accounts(application, (7, 111), (8, 222))
    drafts.current = replace(drafts.current, editor_account_ids=frozenset({8}))
    editor = await open_editor(application, drafts, actor=8)
    screen = DraftEditorsScreen(editor.workspace)
    await screen.load_names()

    async with stage(screen) as ui:
        assert not ui.query('[custom_id*="remove-8"]').exists()
        await ui.press("leave")
        assert any("You left this draft." in text for text in ui.texts())

    assert drafts.current.editor_account_ids == frozenset()


async def test_recovery_confirms_deletion_and_can_show_help_without_the_form() -> None:
    _, drafts = setup()
    draft = drafts.current
    screen = DraftRecoveryScreen(draft.snapshot.id, draft, draft.snapshot.owner_account_id, "retry")
    async with stage(screen) as ui:
        await ui.press("delete")
        assert any("Permanently delete" in text for text in ui.texts())
        await ui.press("help")
        assert any(str(draft.snapshot.id) in text for text in ui.texts())
        assert not ui.query('Button[label="Delete draft"]').exists()
