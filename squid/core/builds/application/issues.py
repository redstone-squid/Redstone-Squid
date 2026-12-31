"""Review one published build against its source evidence."""

import asyncio
import hashlib
from dataclasses import dataclass, replace
from typing import Literal, cast
from uuid import UUID, uuid5

from pydantic import BaseModel, Field, JsonValue

from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.services import BuildService
from squid.core.builds.archive import preview_type, retained_bytes
from squid.core.builds.domain import BuildStatus, Info
from squid.core.builds.domain.measurements import EntranceSpec
from squid.core.builds.domain.models import AttachmentFailureInfo
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.builds.models import Build, Door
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
                upload = await verified_upload(build, issue, jobs)
                if upload is None:
                    return False
                draft = build.source_submission_draft_id
                assert draft is not None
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


async def verified_upload(
    build: Build, issue: AttachmentFailureInfo, jobs: MediaProcessingJobService | None
) -> UUID | None:
    """Return the checked upload, or None while a deterministic job is in progress."""
    draft = build.source_submission_draft_id
    filename = issue["filename"]
    mime = preview_type(filename)
    if not draft or not jobs or not mime:
        msg = "This file cannot be assigned as an image or video."
        raise ValidationError(msg)
    identity = issue["attachment_id"]
    upload = uuid5(draft, f"review:{build.id}:{identity}")
    try:
        data = await asyncio.to_thread(retained_bytes, identity, filename)
    except (OSError, ValueError, TypeError, KeyError) as error:
        msg = "Verified original unavailable."
        raise ValidationError(msg) from error
    job = await jobs.get(upload)
    if job is None:
        await jobs.submit(
            MediaUploadSubmission(draft, MediaKind(mime.split("/")[0]), data, mime, upload),
            authorization=ReviewedUpload(build.id, build.revision, identity),
        )
        return None
    if job.status in {MediaJobStatus.DEAD, MediaJobStatus.DISCARDED}:
        msg = "Media processing failed. The attachment is still open."
        raise ValidationError(msg)
    if job.status != MediaJobStatus.COMPLETED:
        return None
    if job.upload.draft_id != draft or job.upload.source_sha256 != hashlib.sha256(data).hexdigest():
        msg = "The processed file does not match the reviewed original."
        raise ValidationError(msg)
    return upload


class ReviewSize(BaseModel):
    width: int = Field(gt=0, le=1_000_000)
    height: int = Field(gt=0, le=1_000_000)
    depth: int = Field(gt=0, le=1_000_000)
    reported: int | None = Field(gt=0, le=10**18)


class ReviewTiming(BaseModel):
    opening: int | None = Field(ge=0, le=1_000_000)
    closing: int | None = Field(ge=0, le=1_000_000)
    convention: TimingConvention | None


@dataclass
class PreparedReview:
    build: Build
    files: DraftFileEdit | None = None


class ReviewPatch(BaseModel, extra="forbid"):
    build_id: int = Field(gt=0)
    revision: int = Field(gt=0)
    assign: list[str] = []
    exclude: dict[str, str] = {}
    resolve: list[int] = []
    size: ReviewSize | None = None
    timing: ReviewTiming | None = None

    async def prepare(self, builds: BuildService, jobs: MediaProcessingJobService | None) -> PreparedReview | None:
        build = await issue_build(builds, self.build_id)
        if self.revision != build.revision:
            raise BuildRevisionMismatchError(self.build_id, expected=self.revision, current=build.revision)
        info = build.extra_info.copy()
        requested = set(self.assign) | self.exclude.keys()
        if not (requested or self.resolve or self.size or self.timing):
            raise ValidationError
        if len(requested) != len(self.assign) + len(self.exclude) or any(
            not reason.strip() or len(reason) > 400 for reason in self.exclude.values()
        ):
            raise ValidationError
        notes = info.get("inference_review_notes", [])
        if self.resolve:
            if not set(self.resolve) <= set(range(len(notes))):
                raise ValidationError
            remaining = [note for i, note in enumerate(notes) if i not in self.resolve]
            if remaining:
                info["inference_review_notes"] = remaining
            else:
                del info["inference_review_notes"]
        failures = info.get("attachment_failures", [])
        selected = [f for f in failures if f["attachment_id"] in requested]
        if len(selected) != len(requested) or {f["attachment_id"] for f in selected} != requested:
            raise ValidationError
        spec = build.spec()
        if self.size:
            size = self.size
            spec = replace(
                spec,
                dimensions=(size.width, size.height, size.depth),
                reported_volume=size.reported,
                reported_volume_approximate=spec.reported_volume_approximate and size.reported is not None,
            )
        if self.timing:
            t = self.timing
            details = spec.details
            if not isinstance(details, EntranceSpec) or (isinstance(build, Door) and build.scaling is not None):
                raise ValidationError
            if t.convention != spec.timing_convention and (
                details.visible_opening_time is not None or details.visible_closing_time is not None
            ):
                msg = "Use the full editor to change the convention alongside visible timings."
                raise ValidationError(msg)
            spec = replace(
                spec,
                timing_convention=t.convention,
                details=replace(details, normal_opening_time=t.opening, normal_closing_time=t.closing),
            )
        if self.timing or self.size:
            await builds.prepare_edit(build, replace(BuildState.of(build), spec=spec))

        result = PreparedReview(build)
        if selected:
            uploads = []
            resolutions = list(info.get("attachment_resolutions", []))
            for file in selected:
                reason = self.exclude.get(file["attachment_id"])
                if reason is None:
                    uploads.append(await verified_upload(build, file, jobs))
                    reason = "Assigned verified original to this build."
                resolutions.append({"issue": file, "reason": reason.strip(), "added_url": None})
            if None in uploads:
                return None
            if uploads:
                draft = build.source_submission_draft_id
                assert draft is not None
                result.files = DraftFileEdit(
                    draft, tuple(u for u in uploads if u is not None), (), None, EditFileSelection()
                )
            info["attachment_resolutions"] = resolutions
            info["attachment_failures"] = [f for f in failures if f["attachment_id"] not in requested]
        build.extra_info = info
        return result


class ReviewBatch(BaseModel):
    changes: list[ReviewPatch] = Field(min_length=1, max_length=50)


class ReviewCandidate(BaseModel):
    source: int
    source_revision: int
    attachment: str
    target: int
    target_revision: int


@dataclass
class PreviousReview:
    build_id: int
    revision: int
    snapshot: dict[str, JsonValue]

    async def restore(self, builds: BuildService) -> PreparedReview:
        build = await builds.get(self.build_id)
        if not build or build.submission_status != BuildStatus.APPROVED:
            raise NotFoundError
        if self.revision != build.revision:
            raise BuildRevisionMismatchError(build.id, expected=self.revision, current=build.revision)
        # Snapshot extra_info also contains legacy projections. Restore only review fields.
        old = cast(dict[str, JsonValue], self.snapshot["build"])
        previous = cast(Info, old["extra_info"])
        info = dict(build.extra_info)
        for key in ("attachment_failures", "attachment_resolutions", "inference_review_notes"):
            info.pop(key, None)
            if key in previous:
                info[key] = previous.get(key)
        build.extra_info = cast(Info, info)
        media = old.get("retained_media_ids")
        build.retained_media_ids = [UUID(str(item)) for item in media] if isinstance(media, list) else None
        spec = build.spec()
        updated = replace(
            spec,
            dimensions=(
                cast(int | None, old["width"]),
                cast(int | None, old["height"]),
                cast(int | None, old["depth"]),
            ),
            reported_volume=cast(int | None, old["reported_volume"]),
            reported_volume_approximate=bool(old["reported_volume_approximate"]),
        )
        timing = self.snapshot.get("doors") or self.snapshot.get("entrances")
        if (
            isinstance(spec.details, EntranceSpec)
            and isinstance(timing, dict)
            and not (isinstance(build, Door) and build.scaling is not None)
        ):
            updated = replace(
                updated,
                timing_convention=TimingConvention(old["timing_convention"]) if old["timing_convention"] else None,
                details=replace(
                    spec.details,
                    normal_opening_time=cast(int | None, timing["normal_opening_time"]),
                    normal_closing_time=cast(int | None, timing["normal_closing_time"]),
                    normal_opening_time_approximate=bool(timing["normal_opening_time_approximate"]),
                    normal_closing_time_approximate=bool(timing["normal_closing_time_approximate"]),
                ),
            )
        if spec != updated:
            await builds.prepare_edit(build, replace(BuildState.of(build), spec=updated))
        return PreparedReview(build)
