"""Review one published build against its source evidence."""

from dataclasses import dataclass, replace
from typing import Literal, cast
from uuid import UUID

from pydantic import BaseModel, Field, JsonValue

from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.services import BuildService
from squid.core.builds.domain import BuildStatus, Info
from squid.core.builds.domain.measurements import EntranceSpec
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.builds.models import Build, Door
from squid.core.errors import NotFoundError, ValidationError
from squid.core.reports.domain import ReportStatus


async def published_build(builds: BuildService, key: int) -> Build:
    build = await builds.get(key)
    if build is None or build.submission_status != BuildStatus.APPROVED:
        raise NotFoundError
    return build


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
    originals: tuple[str, ...] = ()
    """The unsorted files to publish on the build."""
    questions: ReportStatus | None = None
    changed: bool = True
    """Whether to save the build, which a review that only answers questions leaves alone."""


class ReviewPatch(BaseModel, extra="forbid"):
    build_id: int = Field(gt=0)
    revision: int = Field(gt=0)
    assign: list[str] = []
    exclude: dict[str, str] = {}
    resolve: list[int] = []
    questions: Literal[ReportStatus.ACTIONED, ReportStatus.DISMISSED] | None = None
    """How to close the description cleanup's questions about the build, if at all."""
    size: ReviewSize | None = None
    timing: ReviewTiming | None = None

    async def prepare(self, builds: BuildService) -> PreparedReview:
        build = await published_build(builds, self.build_id)
        if self.revision != build.revision:
            raise BuildRevisionMismatchError(self.build_id, expected=self.revision, current=build.revision)
        info = build.extra_info.copy()
        requested = set(self.assign) | self.exclude.keys()
        changed = bool(requested or self.resolve or self.size or self.timing)
        if not (changed or self.questions):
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

        result = PreparedReview(build, questions=self.questions, changed=changed)
        if selected:
            resolutions = list(info.get("attachment_resolutions", []))
            for file in selected:
                reason = self.exclude.get(file["attachment_id"])
                if reason is None:
                    reason = "Assigned verified original to this build."
                resolutions.append({"issue": file, "reason": reason.strip(), "added_url": None})
            if self.assign and build.source_submission_draft_id is None:
                msg = "This build cannot take files."
                raise ValidationError(msg)
            result.originals = tuple(self.assign)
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
