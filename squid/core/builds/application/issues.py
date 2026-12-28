"""Review one published build against its source evidence."""

import asyncio
import hashlib
from dataclasses import replace
from typing import Literal
from uuid import uuid5

from pydantic import BaseModel, Field

from squid.core.builds.application.services import BuildService
from squid.core.builds.archive import preview_type, retained_bytes
from squid.core.builds.domain import BuildStatus
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.builds.models import Build
from squid.core.errors import NotFoundError, ValidationError
from squid.core.media.application.jobs import MediaProcessingJobService, MediaUploadSubmission, ReviewedUpload
from squid.core.media.domain import MediaKind
from squid.core.media.domain.jobs import MediaJobStatus
from squid.core.submissions.domain.build_edit import DraftFileEdit, EditFileSelection


async def issue_build(builds: BuildService, key: int) -> Build:
    build = await builds.get(key)
    if (
        build is None
        or build.submission_status != BuildStatus.APPROVED
        or not (
            build.pictured_size.volume_conflict
            or build.extra_info.get("attachment_failures")
            or build.extra_info.get("inference_review_notes")
        )
    ):
        raise NotFoundError
    return build


class IssueDecision(BaseModel):
    revision: int
    decision: Literal["measurements", "resolve", "exclude", "assign"]
    index: int = Field(default=0, ge=0)
    reason: str = Field(default="", max_length=400)
    width: int | None = Field(default=None, gt=0, le=1_000_000)
    height: int | None = Field(default=None, gt=0, le=1_000_000)
    depth: int | None = Field(default=None, gt=0, le=1_000_000)
    reported: int | None = Field(default=None, gt=0, le=10**18)

    async def apply(self, builds: BuildService, key: int, jobs: MediaProcessingJobService | None) -> bool:
        """Return false while the worker is preparing an assignment. Keep the issue open until publication."""
        build = await issue_build(builds, key)
        if self.revision != build.revision:
            raise BuildRevisionMismatchError(key, expected=self.revision, current=build.revision)
        spec = build.spec()
        info = build.extra_info.copy()
        files = None
        if self.decision == "measurements":
            if not self.width or not self.height or not self.depth:
                msg = "Enter all three dimensions."
                raise ValidationError(msg)
            spec = replace(
                spec,
                dimensions=(self.width, self.height, self.depth),
                reported_volume=self.reported,
                reported_volume_approximate=spec.reported_volume_approximate and self.reported is not None,
            )
        elif self.decision == "resolve":
            notes = list(info.get("inference_review_notes", []))
            if self.index >= len(notes):
                raise NotFoundError
            notes.pop(self.index)
            if notes:
                info["inference_review_notes"] = notes
            else:
                del info["inference_review_notes"]
        else:
            failures = list(info.get("attachment_failures", []))
            if self.index >= len(failures):
                raise NotFoundError
            issue = failures.pop(self.index)
            reason = self.reason.strip()
            if self.decision == "assign":
                draft = build.source_submission_draft_id
                filename = issue["filename"]
                mime = preview_type(filename)
                if not draft or not jobs or not mime:
                    msg = "This file cannot be assigned as an image or video."
                    raise ValidationError(msg)
                identity = issue["attachment_id"]
                upload = uuid5(draft, f"review:{key}:{identity}")
                try:
                    data = await asyncio.to_thread(retained_bytes, identity, filename)
                except (OSError, ValueError, TypeError, KeyError) as error:
                    msg = "Verified original unavailable."
                    raise ValidationError(msg) from error
                job = await jobs.get(upload)
                if job is None:
                    await jobs.submit(
                        MediaUploadSubmission(draft, MediaKind(mime.split("/")[0]), data, mime, upload),
                        authorization=ReviewedUpload(key, self.revision, identity),
                    )
                    return False
                if job.status in {MediaJobStatus.DEAD, MediaJobStatus.DISCARDED}:
                    msg = "Media processing failed. The attachment is still open."
                    raise ValidationError(msg)
                if job.status != MediaJobStatus.COMPLETED:
                    return False
                if job.upload.draft_id != draft or job.upload.source_sha256 != hashlib.sha256(data).hexdigest():
                    msg = "The processed file does not match the reviewed original."
                    raise ValidationError(msg)
                files = DraftFileEdit(draft, (upload,), (), None, EditFileSelection())
                reason = "Assigned verified original to this build."
            elif not reason:
                msg = "Give a reason for excluding the file."
                raise ValidationError(msg)
            info["attachment_failures"] = failures
            info["attachment_resolutions"] = [
                *info.get("attachment_resolutions", []),
                {"issue": issue, "reason": reason, "added_url": None},
            ]
        await builds.apply_edit(
            key,
            spec,
            extra_info=info,
            reviewed_files=files,
            expected_revision=self.revision,
            source="catalogue_issue_" + self.decision,
        )
        return True
