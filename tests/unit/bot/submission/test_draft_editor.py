"""The private draft panel behind /submit and the saved drafts list.

The panel uses the draft's pinned form schema, saves answers against the revision the submitter
was looking at, and shows each stage of the submission lifecycle. Section editors, the files
editor, and the preview are separate messages that share the panel's DraftWorkspace.
"""

from dataclasses import replace
from typing import override
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from whenever import Instant

import squid_ui as ui
from squid.bot.submission.build_card import build_card
from squid.bot.submission.ui.drafts.category import DraftCategoryScreen
from squid.bot.submission.ui.drafts.panel import DraftEditorScreen
from squid.core.actors import Actor, UserActor
from squid.core.builds.form import (
    CURRENT_SUBMISSION_SCHEMA,
    CURRENT_SUBMISSION_SCHEMA_REVISION,
    ChoiceOption,
    FormManifest,
    SubmissionOrigin,
    build_submission_manifest,
)
from squid.core.edits.domain import (
    Revision,
    RevisionConflictError,
)
from squid.core.submissions.application import (
    AppliedDraftChange,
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
from squid.core.submissions.domain import DraftChange, DraftSnapshot
from squid.core.submissions.errors import DraftAccessDeniedError
from squid.core.tags.application import TagService
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from squid.runtime import BotApplication
from squid_reactivity import transaction
from squid_reactivity.topics import LocalTopicBus
from squid_ui.content.text import source_text
from squid_ui.testing import find, find_all, render_tree, texts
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
    async def change_category(
        self, draft_id: UUID, category: str, *, base_revision: int, now: Instant | None = None
    ) -> StoredDraft:
        kept = build_submission_manifest().carried_answers(
            category, self.current.snapshot.answers, origin=self.current.origin
        )
        moved = self.current.snapshot.recategorize(category, kept, base_revision=base_revision)
        self.current = replace(self.current, snapshot=moved)
        return self.current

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
        return build_submission_manifest()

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
        self,
        *,
        kind: TagSemanticKind | None = None,
        authority: TagAuthority | None = None,
        q: str = "",
        include_families: bool = False,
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


async def open_editor(application: BotApplication, drafts: Drafts, actor: int = 7) -> DraftEditorScreen:
    editor = await DraftEditorScreen.load(
        FakeClient.serving(application),
        drafts.current.snapshot.id,
        resolve_actor=AsyncMock(return_value=UserActor(account_id=actor)),
        changes=LocalTopicBus().topic("submission_draft", str(drafts.current.snapshot.id)),
        render_card=build_card,
    )
    await editor.workspace.projection.reload()
    return editor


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
        render_card=build_card,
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


async def test_public_visibility_reveals_required_license_and_permission() -> None:
    application, drafts = setup()
    assert (await open_editor(application, drafts)).workspace.section("files") is None
    drafts.current = replace(drafts.current, has_schematic=True)
    ws = (await open_editor(application, drafts)).workspace
    rights = ws.section("files")
    assert rights is not None
    assert [field.id for field in rights.fields] == ["schematic_visibility"]
    with transaction() as tx:
        await ws.save_values(tx, {"schematic_visibility": "public_download"})
    rights = ws.section("files")
    assert rights is not None
    assert [field.id for field in rights.fields] == [
        "schematic_visibility",
        "schematic_license",
        "rights_attestation",
    ]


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


async def test_changing_the_category_names_the_answers_it_deletes() -> None:
    application, drafts = setup("door")
    ws = (await open_editor(application, drafts)).workspace
    with transaction() as tx:
        await ws.save_values(tx, {"display_name": "Kept", "opening_width": 3})
    screen = DraftCategoryScreen(ws)
    screen.chosen = "other"
    shown = "\n".join(texts(render_tree(screen)))
    assert "will be deleted: Opening" in shown
    assert "Build name" not in shown
    await ws.change_category("other")
    assert ws.category == "other"
    assert dict(ws.draft.snapshot.answers) == {"display_name": "Kept"}


async def test_editors_change_answers_but_cannot_submit() -> None:
    application, drafts = setup()
    drafts.current = replace(drafts.current, editor_account_ids=frozenset({8}))
    owner = await open_editor(application, drafts)
    editor = await open_editor(application, drafts, actor=8)

    overview = render_tree(editor)
    assert "The owner submits it." in "\n".join(texts(overview))
    assert find(render_tree(owner), ui.semantic.Action, key="submit")
    assert not find_all(overview, ui.semantic.Action, key="submit")
    assert find(overview, ui.semantic.Action, key="editors")
