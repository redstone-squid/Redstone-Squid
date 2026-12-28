"""Record draft commands in transport tests; database tests cover atomic outcomes."""

from collections.abc import Callable
from typing import Protocol, override
from uuid import UUID

from squid.core.edits.application import EditRunner
from squid.core.edits.domain import (
    EditCommand,
    EditOutcome,
    EditReceipt,
    EditResult,
    Revision,
    RevisionConflictError,
)
from squid.core.submissions.application.attachment_edits import DRAFT_ATTACHMENTS, AttachmentValues
from squid.core.submissions.application.drafts import AppliedDraftChange, StoredDraft
from squid.core.submissions.application.edits import answer_change, captured_answers
from squid.core.submissions.domain import DraftChange
from tests.support.acting import ActorBound
from tests.support.edits import bound_revisions


class RecordedDrafts(Protocol):
    async def get_accessible(self, draft_id: UUID) -> StoredDraft: ...

    async def apply_change(self, draft_id: UUID, change: DraftChange, *, locale: str | None) -> AppliedDraftChange: ...


class DraftEditRecorder(ActorBound, EditRunner):
    def __init__(
        self, drafts: RecordedDrafts, *, files: Callable[[AttachmentValues], tuple[AttachmentValues, int]] | None = None
    ) -> None:
        self.drafts = drafts
        self.files = files

    @override
    async def execute(self, command: EditCommand) -> EditResult:
        actor = self.acting_actor()
        expected = bound_revisions(command)[0]
        draft_id = UUID(expected.target.key)
        current = await self.drafts.get_accessible(draft_id)
        if expected.value != current.snapshot.revision:
            raise RevisionConflictError(expected, current.snapshot.revision)
        if command.kind == DRAFT_ATTACHMENTS:
            assert self.files is not None
            previous, revision = self.files(AttachmentValues.model_validate_json(command.values.encoded))
            before, after = previous.edit_values(), command.values
        else:
            change = answer_change(command, expected.value)
            fields = tuple(op.field_id for op in change.operations)
            before = captured_answers(current.snapshot.answers, fields)
            result = await self.drafts.apply_change(draft_id, change, locale=None)
            revision = result.draft.snapshot.revision
            after = captured_answers(result.draft.snapshot.answers, fields)
        revisions = (Revision(expected.target, revision),)
        receipt = EditReceipt(command, before, after, revisions)
        return EditResult(
            EditOutcome(
                command.operation_id, actor.key, command.fingerprint, revisions, changed=before != after, final=False
            ),
            receipt,
        )
