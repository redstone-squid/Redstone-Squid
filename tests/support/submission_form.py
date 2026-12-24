"""In-memory application services for exercising the Discord submission form."""

from dataclasses import replace
from typing import override
from uuid import UUID

from whenever import Instant

from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.form import (
    CURRENT_SUBMISSION_SCHEMA,
    CURRENT_SUBMISSION_SCHEMA_REVISION,
    FormManifest,
    SubmissionOrigin,
    build_edit_manifest,
    build_submission_manifest,
)
from squid.core.errors import JSONValue
from squid.core.messages.domain import MessageSnapshot
from squid.core.pagination import FIRST_PAGE, Page, PageSelector, offset_page
from squid.core.schematics.application.services import SchematicService
from squid.core.submissions.application import (
    AppliedDraftChange,
    FormOptionSet,
    StoredDraft,
    SubmissionDraftService,
    SubmissionFinalizationService,
    SubmissionFormService,
)
from squid.core.submissions.application.drafts import DraftAccess
from squid.core.submissions.application.finalization import SubmissionRequestResult
from squid.core.submissions.application.intake import SubmissionAttachmentIntake, SuppliedAttachment
from squid.core.submissions.domain import DraftChange, DraftSnapshot
from squid.core.submissions.domain.build_edit import DraftEditSource
from squid.core.submissions.domain.source_files import SubmissionSourceFile
from tests.support.acting import ActorBound


class Schematics(SchematicService):
    def __init__(self) -> None:
        pass

    @property
    @override
    def available(self) -> bool:
        return False


class Forms(SubmissionFormService):
    def __init__(self) -> None:
        pass

    @override
    async def manifest(self, *, locale: str | None) -> FormManifest:
        return build_submission_manifest()

    @override
    async def edit_manifest(self, *, locale: str | None) -> FormManifest:
        return build_edit_manifest()

    @override
    async def manifest_revision(self, schema_id: str, revision: int, *, locale: str | None) -> FormManifest | None:
        return build_submission_manifest()

    @override
    async def options(self, source: str, category: str, *, locale: str | None) -> FormOptionSet:
        return FormOptionSet(source, category, 1, ())


class Drafts(ActorBound, SubmissionDraftService):
    def __init__(self) -> None:
        self.current: StoredDraft | None = None

    @override
    async def compose(
        self,
        *,
        owner_account_id: int,
        category: str,
        origin: SubmissionOrigin,
        client_capabilities: frozenset[str],
        locale: str | None,
        source_installation_id: UUID | None = None,
        edit_source: DraftEditSource | None = None,
        initial_answers: dict[str, JSONValue] | None = None,
        predecessor_id: int | None = None,
        iteration_note: str | None = None,
        now: Instant | None = None,
        draft_id: UUID | None = None,
        inferred: bool = False,
        door_expansion: DoorParameterization | None = None,
        source_messages: tuple[MessageSnapshot, ...] = (),
        source_files: tuple[SubmissionSourceFile, ...] = (),
        source_issues: tuple[str, ...] = (),
        inference_run_id: UUID | None = None,
    ) -> StoredDraft:
        assert draft_id is not None
        created = Instant.now()
        return StoredDraft(
            snapshot=DraftSnapshot(
                draft_id,
                owner_account_id,
                CURRENT_SUBMISSION_SCHEMA,
                CURRENT_SUBMISSION_SCHEMA_REVISION,
                category,
                answers=initial_answers or {},
            ),
            predecessor_id=predecessor_id,
            iteration_note=iteration_note,
            origin=origin,
            created_at=created,
            updated_at=created,
            expires_at=created.add(days=7, days_assumed_24h_ok=True),
        )

    @override
    async def create(self, draft: StoredDraft) -> StoredDraft:
        self.current = draft
        return draft

    @override
    async def apply_change(
        self, draft_id: UUID, change: DraftChange, *, locale: str | None, now: Instant | None = None
    ) -> AppliedDraftChange:
        assert self.current is not None
        self.current = replace(self.current, snapshot=self.current.snapshot.apply(change))
        return AppliedDraftChange(self.current)

    @override
    async def get_accessible(
        self, draft_id: UUID, *, access: DraftAccess = DraftAccess.COLLABORATORS_OR_STAFF
    ) -> StoredDraft:
        assert self.current is not None
        return self.current

    @override
    async def capacity(self) -> tuple[int, bool]:
        return 10, True

    @override
    async def list_active(self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20) -> Page[StoredDraft]:
        actor = self.acting_actor()
        account_id = actor.require_account_id()
        items = (self.current,) if self.current and account_id in self.current.account_ids else ()
        return offset_page(items, offset=selector.offset, page_size=page_size)


class Finalization(SubmissionFinalizationService):
    def __init__(self) -> None:
        pass

    @override
    async def status(self, draft_id: UUID) -> SubmissionRequestResult | None:
        return None


class Intake(SubmissionAttachmentIntake):
    def __init__(self) -> None:
        pass

    @override
    async def list(self, draft_id: UUID) -> tuple[SuppliedAttachment, ...]:
        return ()
