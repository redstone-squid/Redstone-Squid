"""Private build queues and revision-checked duplicate resolution."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel

from squid.core.actors import Actor
from squid.core.attachments.service import AttachmentService
from squid.core.builds.application.issues import PreparedReview, PreviousReview, ReviewBatch, ReviewCandidate
from squid.core.builds.application.ports import BuildUnitOfWork
from squid.core.builds.application.review_groups import CleanupQuestion, QueueBuild, ReviewIndex
from squid.core.builds.application.services import BuildService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.door_needs import MissingDoorFact
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.builds.models import Build
from squid.core.conversations.domain import EntryKind, EventKind, NewEntry, Subject
from squid.core.conversations.reasons import ReasonChoice
from squid.core.errors import NotFoundError, ValidationError
from squid.core.i18n import tr
from squid.core.media.application.jobs import MediaJobRepository
from squid.core.media.domain import MediaLimits
from squid.core.media.domain.jobs import OriginalState
from squid.core.pagination import Page, PageSelector, offset_page
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_REJECT,
)
from squid.core.reports.domain import ReportStatus
from squid.core.submissions.domain.build_edit import DraftFileEdit, EditFileSelection
from squid.core.unit_of_work import UnitOfWorkFactory

PAGE_SIZE = 4


class Queue(StrEnum):
    """Published builds with something to clean up."""

    FILES = "files"
    """Files of their posts that nobody has sorted."""
    QUESTIONS = "questions"
    """Facts that disagree with the post or are missing, or a likely duplicate."""


@dataclass(frozen=True, slots=True)
class ReviewItem:
    build: Build
    position: int
    """Its one-based place in the queue."""
    questions: tuple[CleanupQuestion, ...] = ()
    matches: tuple[int, ...] = ()
    """Published builds with the same schematic."""

    @property
    def asked(self) -> bool:
        """Whether the build's own facts are in question. These come first, as on the web."""
        notes = self.build.extra_info.get("inference_review_notes")
        return bool(self.questions or notes or self.build.pictured_size.volume_conflict)


@dataclass(frozen=True, slots=True)
class Inbox:
    category: Queue
    items: tuple[ReviewItem, ...]
    total: int
    offset: int


@dataclass(frozen=True, slots=True)
class DoorMissingFacts:
    build_id: int
    needs: tuple[MissingDoorFact, ...]


class IssueSource(BaseModel):
    link: str
    content: str | None


@dataclass(frozen=True, slots=True)
class IssueEvidence:
    position: int
    """Its one-based place in the queue."""
    sources: list[IssueSource]
    """Its Discord posts, in submission order."""
    shared: dict[str, list[int]]
    """The other builds each unsorted file is open on."""
    files: dict[str, OriginalState]
    """Whether each unsorted file can be published."""
    questions: list[CleanupQuestion]


class ModerationRepository(Protocol):
    async def inbox(self, category: Queue, offset: int) -> Inbox: ...
    async def issues(self, selector: PageSelector, page_size: int) -> Page[int]: ...
    async def issue_position(self, build_id: int) -> int | None: ...
    async def door_needs(self) -> list[DoorMissingFacts]: ...
    async def previous_reviews(self, receipt: UUID, actor: int) -> list[PreviousReview]: ...
    async def queue_builds(self) -> list[QueueBuild]: ...
    async def shared_attachments(self, build: Build) -> dict[str, list[int]]: ...
    async def source_contents(self, build_id: int) -> dict[int, str | None]: ...
    async def questions(self, build_id: int) -> list[CleanupQuestion]: ...
    async def close_questions(self, build_id: int, status: ReportStatus, reviewer: int, receipt: UUID) -> None: ...
    async def reopen_questions(self, receipt: UUID, reviewer: int) -> bool: ...
    async def copy_credits(self, keep: Build, duplicate: Build) -> None: ...


class ModerationUnitOfWork(BuildUnitOfWork, Protocol):
    @property
    def moderation(self) -> ModerationRepository: ...

    @property
    def media_jobs(self) -> MediaJobRepository: ...


@dataclass(frozen=True, slots=True)
class DuplicatePair:
    keep: Build
    duplicate: Build

    def __post_init__(self) -> None:
        if (
            self.keep.id == self.duplicate.id
            or self.keep.category != self.duplicate.category
            or self.keep.submission_status != BuildStatus.APPROVED
            or self.duplicate.submission_status != BuildStatus.APPROVED
        ):
            raise ValidationError(
                tr(t"moderation-approved-pair = Choose two different published builds in the same category.")
            )


class BuildModeration:
    def __init__(
        self,
        factory: UnitOfWorkFactory[ModerationUnitOfWork],
        permissions: PermissionService,
        attachments: AttachmentService,
        *,
        actor: Actor,
    ):
        self._factory = factory
        self.attachments = attachments
        self._permissions = permissions
        self._actor = actor

    async def inbox(self, category: Queue, offset: int = 0) -> Inbox:
        async with self._factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT, uow=uow)
            return await uow.moderation.inbox(category, offset)

    async def issues(self, selector: PageSelector, page_size: int) -> Page[int]:
        async with self._factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT, uow=uow)
            return await uow.moderation.issues(selector, page_size)

    async def door_needs(self, selector: PageSelector, page_size: int) -> Page[DoorMissingFacts]:
        """Page published expandable and tileable doors that lack facts records need, worst first."""
        async with self._factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT, uow=uow)
            doors = await uow.moderation.door_needs()
        return offset_page(doors, offset=selector.offset, page_size=page_size)

    async def review_index(self) -> ReviewIndex:
        async with self._factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT, uow=uow)
            return ReviewIndex.from_builds(await uow.moderation.queue_builds())

    async def review_batch(self, batch: ReviewBatch, builds: BuildService) -> UUID:
        """Save every change together, and return the receipt that undoes them."""
        await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT)
        if len({c.build_id for c in batch.changes}) != len(batch.changes):
            raise ValidationError
        return await self._save_reviews([await change.prepare(builds) for change in batch.changes])

    async def add_candidate(self, request: ReviewCandidate, builds: BuildService) -> UUID:
        """Extend the candidate list using an open original, never a caller-supplied filename."""
        await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT)
        source = await builds.get(request.source)
        target = await builds.get(request.target)
        if not source or not target or not target.source_submission_draft_id:
            raise NotFoundError
        for build, revision in ((source, request.source_revision), (target, request.target_revision)):
            if build.submission_status != BuildStatus.APPROVED:
                raise NotFoundError
            if build.revision != revision:
                raise BuildRevisionMismatchError(build.id, expected=revision, current=build.revision)
        file = next(
            (f for f in source.extra_info.get("attachment_failures", []) if f["attachment_id"] == request.attachment),
            None,
        )
        pending = target.extra_info.get("attachment_failures", [])
        if not file or any(f["attachment_id"] == request.attachment for f in pending):
            raise ValidationError
        target.extra_info = target.extra_info.copy()
        target.extra_info["attachment_failures"] = [*pending, file]
        return await self._save_reviews([PreparedReview(target)], evidence=source)

    async def undo_reviews(self, receipt: UUID, builds: BuildService) -> None:
        async with self._factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT, uow=uow)
            previous = await uow.moderation.previous_reviews(receipt, self._actor.require_account_id())
        await self._save_reviews([await state.restore(builds) for state in previous], undoing=receipt)

    async def _save_reviews(
        self, prepared: list[PreparedReview], *, evidence: Build | None = None, undoing: UUID | None = None
    ) -> UUID:
        actor = self._actor.require_account_id()
        receipt = uuid4()
        checked = [item.build for item in prepared]
        if evidence:
            checked.append(evidence)
        async with self._factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT, uow=uow)
            # A save that only answered a question changed no build.
            if undoing and not await uow.moderation.reopen_questions(undoing, actor) and not prepared:
                raise NotFoundError
            # Drafts lock before builds, as when a submission is finalized.
            files: dict[int, DraftFileEdit] = {}
            for item in sorted(prepared, key=lambda item: item.build.id):
                draft = item.build.source_submission_draft_id
                if item.originals and draft is not None:
                    uploads = [
                        await uow.media_jobs.attach_original(draft, original, MediaLimits(), editing=False)
                        for original in item.originals
                    ]
                    files[item.build.id] = DraftFileEdit(draft, tuple(uploads), (), None, EditFileSelection())
            for build in sorted(checked, key=lambda b: b.id):
                current = await uow.builds.get_for_update(build.id)
                if (
                    not current
                    or current.revision != build.revision
                    or current.submission_status != BuildStatus.APPROVED
                ):
                    raise BuildRevisionMismatchError(
                        build.id, expected=build.revision, current=current.revision if current else None
                    )
            async with uow.builds.editing(
                actor=actor,
                source="catalogue_issue_batch" if undoing is None else "catalogue_issue_undo",
                correlation_kind="catalogue_review",
                correlation_id=str(receipt),
            ):
                for item in prepared:
                    if item.changed:
                        await uow.builds.save(item.build)
                    if item.build.id in files:
                        await uow.builds.apply_files(item.build, files[item.build.id], actor)
                    if item.questions:
                        await uow.moderation.close_questions(item.build.id, item.questions, actor, receipt)
            await uow.commit()
        return receipt

    async def issue_evidence(self, build: Build) -> IssueEvidence:
        """Read what staff decide a queued build's issues by.

        Raises:
            NotFoundError: The build has no open issue.
        """
        async with self._factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT, uow=uow)
            position = await uow.moderation.issue_position(build.id)
            if position is None:
                raise NotFoundError
            links = [(ref.id, link) for ref in build.source_messages if (link := ref.link) is not None]
            contents = await uow.moderation.source_contents(build.id) if links else {}
            sources = [IssueSource(link=link, content=contents.get(key)) for key, link in links]
            return IssueEvidence(
                position,
                sources,
                await uow.moderation.shared_attachments(build),
                await uow.media_jobs.original_states(
                    [file["attachment_id"] for file in build.extra_info.get("attachment_failures", [])], MediaLimits()
                ),
                await uow.moderation.questions(build.id),
            )

    async def preview(self, keep: int, duplicate: int) -> DuplicatePair:
        async with self._factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT, BUILD_SUBMISSION_REJECT, uow=uow)
            builds = await uow.builds.get_many((keep, duplicate))
            if len(builds) != 2:
                raise ValidationError(tr(t"moderation-missing = One of these builds no longer exists."))
            return DuplicatePair(builds[0], builds[1])

    async def merge_revisions(self, keep: int, duplicate: int, keep_revision: int, duplicate_revision: int) -> None:
        pair = await self.preview(keep, duplicate)
        for build, expected in ((pair.keep, keep_revision), (pair.duplicate, duplicate_revision)):
            if build.revision != expected:
                raise BuildRevisionMismatchError(build.id, expected=expected, current=build.revision)
        await self.merge(pair)

    async def merge(self, preview: DuplicatePair) -> None:
        """Reject only the duplicate, giving the kept build as the `duplicate` reason.

        Evidence, claims and historical rows stay on their original builds.
        """
        actor = self._actor.require_account_id()
        async with self._factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT, BUILD_SUBMISSION_REJECT, uow=uow)
            locked: dict[int, Build] = {}
            for previous in sorted((preview.keep, preview.duplicate), key=lambda b: b.id):
                build = await uow.builds.get_for_update(previous.id)
                if build is None or build.revision != previous.revision:
                    raise BuildRevisionMismatchError(
                        previous.id, expected=previous.revision, current=build.revision if build else None
                    )
                locked[previous.id] = build
            pair = DuplicatePair(locked[preview.keep.id], locked[preview.duplicate.id])
            async with uow.builds.editing(
                actor=actor,
                source="duplicate_resolution",
                operation="moderation",
                correlation_kind="duplicate",
                correlation_id=f"{pair.duplicate.id}:{pair.keep.id}",
                comment=f"Merged duplicate #{pair.duplicate.id} into #{pair.keep.id}",
            ):
                await uow.moderation.copy_credits(pair.keep, pair.duplicate)
                await uow.builds.reject(pair.duplicate)
            await uow.conversations.append(
                Subject(pair.duplicate.id),
                NewEntry(
                    kind=EntryKind.EVENT,
                    event=EventKind.REJECTED,
                    author_account_id=actor,
                    from_staff=True,
                    reasons=(ReasonChoice(code="duplicate", build_id=pair.keep.id),),
                    revision=pair.duplicate.revision,
                ),
            )
            await uow.commit()
