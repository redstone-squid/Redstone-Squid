"""Move a published post's unsorted files onto a new build split from one of its builds."""

from collections.abc import Sequence
from uuid import UUID

from pydantic import BaseModel, Field

from squid.core.builds.application.issues import published_build
from squid.core.builds.application.services import BuildService
from squid.core.errors import ValidationError
from squid.core.media.application.jobs import MediaProcessingJobService
from squid.core.media.domain.jobs import OriginalState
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
    ) -> None:
        self._builds = builds
        self._editor = editor
        self._drafts = drafts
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
        for file in files:
            holder = await published_build(self._builds, file.build_id)
            failures = holder.extra_info.get("attachment_failures", [])
            if all(item["attachment_id"] != file.attachment for item in failures):
                raise ValidationError
        states = await self._jobs.original_states([file.attachment for file in files])
        if any(state is not OriginalState.READY for state in states.values()):
            msg = "Only processed images and videos can move to the new build."
            raise ValidationError(msg)
        await self._editor.create(
            build_id, source.category.value, capabilities, locale, split_revision=revision, draft_id=draft_id
        )
        for file in files:
            await self._jobs.attach_original(draft_id, file.attachment)
        return await self._drafts.get_accessible(draft_id)
