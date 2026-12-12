"""The private draft panel behind /build submit and /build drafts.

The panel uses the draft's pinned form schema, saves answers against the revision the submitter
was looking at, and shows each stage of the submission lifecycle. Section editors, the files
editor, and the preview are separate messages that share the panel's DraftWorkspace.
"""

import dataclasses
from dataclasses import replace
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
from squid.bot.submission.ui.sections import SectionEditorScreen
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
from squid.core.edits.domain import (
    Revision,
    RevisionConflictError,
)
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
from squid.core.submissions.errors import DraftAccessDeniedError
from squid.core.tags.application import TagService
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from squid.runtime import BotApplication
from squid_reactivity import transaction
from squid_reactivity.topics import LocalTopicBus
from squid_ui.content.text import source_text
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.testing import stage
from squid_ui.testing import find, find_all, labels, texts
from tests.support.acting import ActorBound
from tests.support.discord import FakeClient
from tests.support.draft_edits import DraftEditRecorder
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
        assert ui.has_text("Name and credits")

        await first.submit({"capture_size": "3x4x5"})
        assert ui.has_text("Build dimensions: 3 x 4 x 5")

        await stale.submit({"capture_size": "9x9x9"})
        assert ui.has_text("Build dimensions: 3 x 4 x 5")
    answers = drafts.current.snapshot.answers
    assert (answers["capture_width"], answers["capture_height"], answers["capture_depth"]) == (3, 4, 5)
    assert len(drafts.changes) == 1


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


@pytest.mark.parametrize(("text", "ticks"), [("30gt", 30), ("15rt", 30), ("1.5s", 30), ("3 redstone ticks", 6)])
def test_timings_accept_explicit_units(text: str, ticks: int) -> None:
    assert parse_build_ticks(text) == ticks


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
        assert ui.is_visible("remove_file")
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
        assert ui.has_text("Build name: Changed elsewhere")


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


async def test_empty_catalogue_search_can_be_cleared_without_losing_selections() -> None:
    ws = (await open_editor(*setup())).workspace
    async with stage(SectionEditorScreen(ws, "tags")) as ui:
        await ui.select("pick_restrictions", ["funnel"])
        form = await ui.press("search_restrictions", expect="form")
        await form.submit({"query": "no-such-tag"})
        assert ui.has_text("No matching choices")

        await ui.press("clear_restrictions")
        options = ui.control("pick_restrictions").payload["options"]
        assert {option["value"] for option in options} == {"funnel", "full_lamp"}
        assert [option["value"] for option in options if option.get("default")] == ["funnel"]
        assert not ui.is_visible(selector='Button[label="Clear search"]')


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
        assert ui.has_text("<@333>")
        assert ui.has_text("<@111>")
        await ui.press("remove-9")
        assert "Nobody else can edit this draft yet." in ui.texts()

    assert drafts.current.editor_account_ids == frozenset()


async def test_recovery_confirms_deletion_and_can_show_help_without_the_form() -> None:
    _, drafts = setup()
    draft = drafts.current
    screen = DraftRecoveryScreen(draft.snapshot.id, draft, draft.snapshot.owner_account_id, "retry")
    async with stage(screen) as ui:
        await ui.press("delete")
        assert ui.has_text("Permanently delete")
        await ui.press("help")
        assert ui.has_text(str(draft.snapshot.id))
        assert not ui.is_visible(selector='Button[label="Delete draft"]')
