"""Move a published post's unsorted files onto a new build split from one of its builds."""

from collections.abc import Sequence
from uuid import UUID, uuid5

from pydantic import BaseModel, Field

from squid.core.attachments.service import AttachmentService, preview_type
from squid.core.builds.application.issues import published_build
from squid.core.builds.application.services import BuildService
from squid.core.errors import ValidationError
from squid.core.media.application.jobs import (
    MediaDraftUploadAuthorization,
    MediaProcessingJobService,
    MediaUploadSubmission,
)
from squid.core.media.domain import MediaKind
from squid.core.submissions.application.drafts import StoredDraft, SubmissionDraftService
from squid.core.submissions.application.finalization import DraftEditor


class SplitFile(BaseModel):
    """An unsorted file, found through any build it is still open on."""

    build_id: int = Field(gt=0)
    attachment: str


class BuildSplits:
    def __init__(
        self,
        builds: BuildService,
        editor: DraftEditor,
        drafts: SubmissionDraftService,
        jobs: MediaProcessingJobService,
        attachments: AttachmentService,
    ) -> None:
        self._builds = builds
        self._editor = editor
        self._drafts = drafts
        self._attachments = attachments
        self._jobs = jobs

    async def start(
        self,
        build_id: int,
        revision: int,
        files: Sequence[SplitFile],
        *,
        draft_id: UUID,
        capabilities: frozenset[str],
        locale: str | None,
    ) -> StoredDraft:
        """Draft a new build from `build_id` with these files attached. Repeating a call resumes it.

        The files stay open on their builds until a review settles them.
        """
        source = await published_build(self._builds, build_id)
        chosen = []
        for file in files:
            holder = await published_build(self._builds, file.build_id)
            failures = holder.extra_info.get("attachment_failures", [])
            failure = next((item for item in failures if item["attachment_id"] == file.attachment), None)
            mime = None if failure is None else preview_type(failure["filename"])
            if failure is None or mime is None:
                raise ValidationError
            chosen.append((file.attachment, failure["filename"], mime))
        await self._editor.create(
            build_id, source.category.value, capabilities, locale, split_revision=revision, draft_id=draft_id
        )
        for identity, filename, mime in chosen:
            upload = uuid5(draft_id, f"split:{identity}")
            if await self._jobs.get(upload) is not None:
                continue
            try:
                data = await self._attachments.read(identity, filename)
            except (OSError, ValueError, TypeError, KeyError) as error:
                msg = "Verified original unavailable."
                raise ValidationError(msg) from error
            # Each upload advances the draft's revision.
            draft = await self._drafts.get_accessible(draft_id)
            await self._jobs.submit(
                MediaUploadSubmission(
                    draft_id, MediaKind(mime.split("/")[0]), data, mime, upload, attachment_id=UUID(identity)
                ),
                authorization=MediaDraftUploadAuthorization(draft.snapshot.owner_account_id, draft.snapshot.revision),
            )
        return await self._drafts.get_accessible(draft_id)
