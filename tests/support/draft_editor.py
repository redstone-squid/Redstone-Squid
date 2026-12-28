"""The private draft panel behind /submit and the saved drafts list.

The panel uses the draft's pinned form schema, saves answers against the revision the submitter
was looking at, and shows each stage of the submission lifecycle. Section editors, the files
editor, and the preview are separate messages that share the panel's DraftWorkspace.
"""

from dataclasses import replace
from typing import override
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

from whenever import Instant

from squid.bot.submission.build_card import build_card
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
from squid.core.submissions.application import (
    AppliedDraftChange,
    FormOptionSet,
    StoredDraft,
    SubmissionDraftService,
    SubmissionFinalizationService,
    SubmissionFormService,
)
from squid.core.submissions.application.attachment_edits import AttachmentValues, FileMembership
from squid.core.submissions.application.drafts import DraftAccess
from squid.core.submissions.application.finalization import SubmissionRequestResult
from squid.core.submissions.application.intake import SubmissionAttachmentIntake, SuppliedAttachment
from squid.core.submissions.domain import DraftChange, DraftSnapshot
from squid.core.submissions.errors import DraftAccessDeniedError
from squid.core.tags.application import TagService
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from squid.runtime import BotApplication
from squid_reactivity.topics import LocalTopicBus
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
    def __init__(self, drafts: Drafts) -> None:
        self.drafts = drafts
        self.files: tuple[SuppliedAttachment, ...] = ()
        self.removed: set[UUID] = set()

    def _apply_membership(self, values: AttachmentValues) -> tuple[AttachmentValues, int]:
        """Keep the original file order when a removal is undone."""
        before = AttachmentValues(
            files=tuple(
                FileMembership(source_id=item.source_id, present=item.source_id not in self.removed)
                for item in values.files
            )
        )
        for item in values.files:
            if item.present:
                self.removed.discard(item.source_id)
            else:
                self.removed.add(item.source_id)
        draft = self.drafts.current
        snapshot = replace(draft.snapshot, revision=draft.snapshot.revision + 1)
        self.drafts.current = replace(draft, snapshot=snapshot)
        return before, snapshot.revision

    @override
    async def list(self, draft_id: UUID) -> tuple[SuppliedAttachment, ...]:
        return tuple(file for file in self.files if file.id not in self.removed)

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
    intake = Intake(drafts)
    application = bot_application(
        submission_drafts=drafts,
        edits=DraftEditRecorder(drafts, files=intake._apply_membership),
        submission_forms=Forms(),
        submission_finalization=Finalization(),
        submission_intake=intake,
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
