"""Private build queues and revision-checked duplicate resolution."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel

from squid.core.actors import Actor
from squid.core.builds.application.ports import BuildUnitOfWork
from squid.core.builds.application.review_groups import QueueBuild, ReviewIndex
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.door_needs import MissingDoorFact
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.builds.models import Build
from squid.core.conversations.application import ConversationRepository
from squid.core.conversations.domain import EntryKind, EventKind, NewEntry, Subject
from squid.core.conversations.reasons import ReasonChoice
from squid.core.errors import NotFoundError, ValidationError
from squid.core.i18n import tr
from squid.core.pagination import Page, PageSelector, offset_page
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_REJECT,
    BUILD_SUBMISSION_VIEW_PENDING,
)
from squid.core.unit_of_work import UnitOfWorkFactory

PAGE_SIZE = 4


class Queue(StrEnum):
    PENDING = "pending"
    INCOMPLETE = "incomplete"
    NOTES = "notes"
    MEDIA = "media"
    CONFLICT = "conflict"
    DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True)
class ReviewItem:
    build: Build
    no_evidence: bool
    mirror_failed: bool
    matches: tuple[int, ...] = ()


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


class ModerationRepository(Protocol):
    async def inbox(self, category: Queue, offset: int) -> Inbox: ...
    async def issues(self, selector: PageSelector, page_size: int) -> Page[int]: ...
    async def issue_position(self, build_id: int) -> int | None: ...
    async def door_needs(self) -> list[DoorMissingFacts]: ...
    async def queue_builds(self) -> list[QueueBuild]: ...
    async def shared_attachments(self, build: Build) -> dict[str, list[int]]: ...
    async def source_contents(self, build_id: int) -> dict[int, str | None]: ...
    async def copy_credits(self, keep: Build, duplicate: Build) -> None: ...


class ModerationUnitOfWork(BuildUnitOfWork, Protocol):
    @property
    def moderation(self) -> ModerationRepository: ...

    @property
    def conversations(self) -> ConversationRepository: ...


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
        self, factory: UnitOfWorkFactory[ModerationUnitOfWork], permissions: PermissionService, *, actor: Actor
    ):
        self._factory = factory
        self._permissions = permissions
        self._actor = actor

    async def inbox(self, category: Queue, offset: int = 0) -> Inbox:
        async with self._factory() as uow:
            node = BUILD_SUBMISSION_VIEW_PENDING if category == Queue.PENDING else BUILD_SUBMISSION_EDIT
            await self._permissions.require(self._actor, node, uow=uow)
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

    async def issue_evidence(self, build: Build) -> tuple[int, list[IssueSource], dict[str, list[int]]]:
        """Return the one-based queue position and server sources in submission order."""
        async with self._factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_EDIT, uow=uow)
            position = await uow.moderation.issue_position(build.id)
            if position is None:
                raise NotFoundError
            links = [(ref.id, link) for ref in build.source_messages if (link := ref.link) is not None]
            contents = await uow.moderation.source_contents(build.id) if links else {}
            sources = [IssueSource(link=link, content=contents.get(key)) for key, link in links]
            return position, sources, await uow.moderation.shared_attachments(build)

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
