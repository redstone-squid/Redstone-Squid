"""Stage upload bytes before committing an atomic attachment addition or replacement."""

from uuid import UUID

from squid.core.actors import Actor
from squid.core.edits.domain import EditCommand, Revision, RevisionConflictError
from squid.core.errors import ConflictError, ValidationError
from squid.core.submissions.application.attachment_edits import (
    DRAFT_ATTACHMENTS,
    AttachmentEditUnitOfWork,
    AttachmentValues,
    FileMembership,
)
from squid.core.submissions.application.drafts import SubmissionDraftService
from squid.core.submissions.application.edits import draft_target
from squid.core.submissions.application.intake import classify_supplied_file
from squid.core.unit_of_work import UnitOfWorkFactory


class DraftAttachmentUploads:
    """Stage files hidden from the draft until a versioned membership command accepts them.

    Staged files are recorded as removed attachments, so cleanup keeps them while the
    draft can still be edited (see `draft_keeps_file`).
    """

    def __init__(
        self,
        drafts: SubmissionDraftService,
        factory: UnitOfWorkFactory[AttachmentEditUnitOfWork],
        *,
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._drafts = drafts
        self._factory = factory

    async def stage(self, draft_id: UUID, revision: int, files: tuple[FileMembership, ...]) -> None:
        actor = self._actor
        async with self._factory() as uow:
            draft = await self._drafts.get_accessible_in(uow, draft_id, actor)
            if draft.snapshot.revision != revision:
                raise RevisionConflictError(Revision(draft_target(draft_id), revision), draft.snapshot.revision)
            await uow.attachment_edits.stage(draft, files)
            await uow.commit()

    async def stage_replacement(
        self,
        draft_id: UUID,
        original: UUID,
        source_id: UUID,
        filename: str,
        content_type: str | None,
        *,
        revision: int | None = None,
    ) -> EditCommand:
        """Stage a replacement and pin its membership edit to the current draft.

        Register the bytes before executing the returned command. A retry may
        resume a hidden upload while the original is still present.
        """
        if source_id == original or not source_id.int or not filename.strip() or len(filename) > 255:
            msg = "A replacement requires a new file identifier and a filename."
            raise ValidationError(msg)
        kind = classify_supplied_file(filename, content_type)
        replacement = FileMembership(source_id=source_id, present=True, filename=filename, kind=kind)
        async with self._factory() as uow:
            await uow.attachment_edits.lock(draft_id)
            draft = await self._drafts.get_accessible_in(uow, draft_id, self._actor)
            expected = Revision(draft_target(draft_id), draft.snapshot.revision)
            if revision is not None and revision != expected.value:
                raise RevisionConflictError(Revision(expected.target, revision), expected.value)
            removed = FileMembership(source_id=original, present=False)
            before = await uow.attachment_edits.read(draft, (removed, replacement))
            if not before.files[0].present:
                msg = "The original file has already been removed."
                raise ConflictError(msg)
            if before.files[1].present:
                msg = "The replacement source is already attached."
                raise ConflictError(msg)
            await uow.attachment_edits.stage(draft, (replacement,), resume=True)
            await uow.commit()
        values = AttachmentValues(files=(removed, replacement))
        return EditCommand(DRAFT_ATTACHMENTS, (expected,), values.edit_values())
