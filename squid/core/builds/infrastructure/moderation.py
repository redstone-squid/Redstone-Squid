"""Read the build review queues and copy credits without reassigning ownership."""

import asyncio
from collections.abc import Callable, Sequence
from uuid import UUID

from sqlalchemy import BigInteger, ColumnElement, NotNullable, func, insert, select, update
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from whenever import Instant

from squid.core.builds.application.issues import PreviousReview
from squid.core.builds.application.moderation import PAGE_SIZE, DoorMissingFacts, Inbox, Queue, ReviewItem
from squid.core.builds.application.review_groups import CleanupQuestion, QueueBuild
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.door_needs import MissingDoorFact
from squid.core.builds.domain.events import BuildEdited
from squid.core.builds.history_models import BuildHistoryEntry, BuildHistorySnapshot
from squid.core.builds.infrastructure.repository import PostgresBuildRepository
from squid.core.builds.models import Build, BuildCredit, BuildSourceMessage, Door
from squid.core.events.infrastructure.repository import publish_domain_event
from squid.core.messages.models import Message
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.reports.domain import ReportStatus
from squid.core.reports.models import CatalogueReport

_CONFLICT = (
    ~Build.dimensions_approximate
    & ~Build.reported_volume_approximate
    & (Build.reported_volume != Build.width.cast(BigInteger) * Build.height * Build.depth)
)
_NOTES = func.jsonb_array_length(Build.extra_info["inference_review_notes"]) > 0
_ATTACHMENTS = func.jsonb_array_length(Build.extra_info["attachment_failures"]) > 0
_OPEN_QUESTION = (CatalogueReport.status == ReportStatus.OPEN) & CatalogueReport.cleanup_revision.is_not(None)
_QUESTIONS = select(CatalogueReport.id).where(CatalogueReport.build_id == Build.id, _OPEN_QUESTION).exists()
_ISSUE = (Build.submission_status == BuildStatus.APPROVED) & (_CONFLICT | _NOTES | _ATTACHMENTS | _QUESTIONS)


class PostgresModeration:
    def __init__(self, session: Callable[[], AsyncSession], builds: PostgresBuildRepository):
        self._session = session
        self._builds = builds

    async def issues(self, selector: PageSelector, page_size: int) -> Page[int]:
        return await KeysetOrder("catalogue-issues", Build.id, Build.id, descending=False).page(
            self._session(), select(Build.id).where(_ISSUE), selector, page_size=page_size
        )

    async def issue_position(self, build_id: int) -> int | None:
        # Count through this ID only if it still ends the prefix of the queue.
        return await self._session().scalar(
            select(func.count())
            .select_from(Build)
            .where(_ISSUE, Build.id <= build_id)
            .having(func.max(Build.id) == build_id)
        )

    async def door_needs(self) -> list[DoorMissingFacts]:
        """Published doors of more than one size that lack something, by what they lack and then by ID."""
        rows = (
            await self._session().execute(
                select(Door.id, NotNullable(Door.scaling)).where(
                    Door.submission_status == BuildStatus.APPROVED, Door.scaling.is_not(None)
                )
            )
        ).all()

        def lacking() -> list[DoorMissingFacts]:
            doors = (DoorMissingFacts(build_id, MissingDoorFact.of(scaling)) for build_id, scaling in rows)
            order = list(MissingDoorFact)
            return sorted(
                (door for door in doors if door.needs),
                key=lambda door: ([order.index(need) for need in door.needs], door.build_id),
            )

        # The first look at every door's formulas can take a second.
        return await asyncio.to_thread(lacking)

    async def previous_reviews(self, receipt: UUID, actor: int) -> list[PreviousReview]:
        before = aliased(BuildHistorySnapshot)
        after = aliased(BuildHistorySnapshot)
        rows = await self._session().execute(
            select(BuildHistoryEntry.build_id, after.build_revision, before.snapshot)
            .join(before, before.id == BuildHistoryEntry.before_state_id)
            .join(after, after.id == BuildHistoryEntry.after_state_id)
            .where(
                BuildHistoryEntry.actor_account_id == actor,
                BuildHistoryEntry.source == "catalogue_issue_batch",
                BuildHistoryEntry.correlation_kind == "catalogue_review",
                BuildHistoryEntry.correlation_id == str(receipt),
            )
        )
        return [PreviousReview(key, revision, snapshot) for key, revision, snapshot in rows]

    async def queue_builds(self) -> list[QueueBuild]:
        creators = select(func.array_agg(BuildCredit.name)).where(BuildCredit.build_id == Build.id).scalar_subquery()
        messages = (
            select(func.array_agg(BuildSourceMessage.message_id))
            .join(Message, Message.id == BuildSourceMessage.message_id)
            .where(Message.guild_id.is_not(None), Message.channel_id.is_not(None), Message.deleted_at.is_(None))
            .where(BuildSourceMessage.build_id == Build.id)
            .scalar_subquery()
        )
        questions = (
            select(func.array_agg(aggregate_order_by(CatalogueReport.note, CatalogueReport.id)))
            .where(CatalogueReport.build_id == Build.id, _OPEN_QUESTION)
            .scalar_subquery()
        )
        rows = await self._session().execute(
            select(
                Build.id,
                Build.revision,
                Build.submission_time,
                creators,
                messages,
                Build.extra_info["attachment_failures"],
                Build.extra_info["inference_review_notes"],
                questions,
                _CONFLICT,
            )
            .where(_ISSUE)
            .order_by(Build.id)
        )
        return [
            QueueBuild(
                id=key,
                revision=revision,
                date=str(date)[:10] if date else "",
                creators=names or [],
                sources=[str(message) for message in links or []],
                attachments=[f["attachment_id"] for f in files or []],
                notes=notes or [],
                questions=[CleanupQuestion.from_note(note) for note in asked or []],
                conflict=bool(conflict),
            )
            for key, revision, date, names, links, files, notes, asked, conflict in rows
        ]

    async def questions(self, build_id: int) -> list[CleanupQuestion]:
        notes = await self._session().scalars(
            select(CatalogueReport.note)
            .where(CatalogueReport.build_id == build_id, _OPEN_QUESTION)
            .order_by(CatalogueReport.id)
        )
        return [CleanupQuestion.from_note(note or "") for note in notes]

    async def close_questions(self, build_id: int, status: ReportStatus, reviewer: int, receipt: UUID) -> None:
        await self._session().execute(
            update(CatalogueReport)
            .where(CatalogueReport.build_id == build_id, _OPEN_QUESTION)
            .values(status=status, reviewer_id=reviewer, resolved_at=func.now(), resolution_id=receipt)
        )

    async def reopen_questions(self, receipt: UUID, reviewer: int) -> bool:
        """Reopen what a save closed, and say whether it had closed any."""
        reopened = await self._session().scalars(
            update(CatalogueReport)
            .where(CatalogueReport.resolution_id == receipt, CatalogueReport.reviewer_id == reviewer)
            .values(status=ReportStatus.OPEN, reviewer_id=None, resolved_at=None, resolution_id=None)
            .returning(CatalogueReport.id)
        )
        return bool(reopened.all())

    async def shared_attachments(self, build: Build) -> dict[str, list[int]]:
        candidates: dict[str, list[int]] = {
            f["attachment_id"]: [] for f in build.extra_info.get("attachment_failures", [])
        }
        if not candidates:
            return {}
        rows = await self._session().execute(
            select(Build.id, Build.extra_info["attachment_failures"])
            .where(Build.submission_status == BuildStatus.APPROVED, Build.id != build.id, _ATTACHMENTS)
            .order_by(Build.id)
        )
        for other, files in rows:
            for file in files:
                if file["attachment_id"] in candidates:
                    candidates[file["attachment_id"]].append(other)
        return candidates

    async def source_contents(self, build_id: int) -> dict[int, str | None]:
        rows = await self._session().execute(
            select(Message.id, Message.content)
            .join(BuildSourceMessage, BuildSourceMessage.message_id == Message.id)
            .where(
                BuildSourceMessage.build_id == build_id,
                Message.deleted_at.is_(None),
                Message.guild_id.is_not(None),
                Message.channel_id.is_not(None),
            )
        )
        return dict(rows.all())

    async def inbox(self, category: Queue, offset: int) -> Inbox:
        session = self._session()
        published = Build.submission_status == BuildStatus.APPROVED
        candidates = func.jsonb_array_elements(Build.extra_info["schematic_duplicates"]).table_valued("value")
        other = aliased(Build, name="candidate")
        matches = (
            select(other.id)
            .select_from(candidates)
            .join(other, other.id == candidates.c.value.op("->>")("build_id").cast(BigInteger))
            .where(
                other.submission_status == BuildStatus.APPROVED,
                other.id != Build.id,
                other.category == Build.category,
            )
            .correlate(Build)
        )

        async def listed(condition: ColumnElement[bool]) -> Sequence[int]:
            return (await session.scalars(select(Build.id).where(published, condition).order_by(Build.id))).all()

        if category is Queue.FILES:
            ids = await listed(_ATTACHMENTS)
        else:
            asked = await listed(_CONFLICT | _NOTES | _QUESTIONS)
            doors = [door.build_id for door in await self.door_needs()]
            ids = list(dict.fromkeys([*asked, *doors, *await listed(matches.exists())]))
        offset = max(0, min(offset, ((len(ids) - 1) // PAGE_SIZE) * PAGE_SIZE))
        shown = ids[offset : offset + PAGE_SIZE]
        builds = await self._builds.get_many(shown)
        related = {entry["build_id"] for build in builds for entry in build.extra_info.get("schematic_duplicates", [])}
        live = (
            dict(
                (await session.execute(select(Build.id, Build.category).where(published, Build.id.in_(related)))).all()
            )
            if related
            else {}
        )
        items = [
            ReviewItem(
                build,
                offset + shown.index(build.id) + 1,
                tuple(await self.questions(build.id)),
                tuple(
                    entry["build_id"]
                    for entry in build.extra_info.get("schematic_duplicates", [])
                    if entry["build_id"] != build.id and live.get(entry["build_id"]) == build.category
                ),
            )
            for build in builds
            if build.submission_status == BuildStatus.APPROVED
        ]
        return Inbox(category, tuple(items), len(ids), offset)

    async def copy_credits(self, keep: Build, duplicate: Build) -> None:
        """Copy the underlying ownership, including hidden and conflict states that public DTOs omit."""
        session = self._session()
        credits = (
            await session.scalars(
                select(BuildCredit)
                .where(BuildCredit.build_id.in_((keep.id, duplicate.id)))
                .order_by(BuildCredit.build_id, BuildCredit.position)
                .with_for_update()
            )
        ).all()
        retained = [c for c in credits if c.build_id == keep.id]
        position = max((c.position for c in retained), default=-1) + 1
        seen = {(c.to_credit(), c.account_source, c.account_id) for c in retained}
        additions = []
        for row in credits:
            key = (row.to_credit(), row.account_source, row.account_id)
            if row.build_id == keep.id or key in seen:
                continue
            seen.add(key)
            additions.append(
                dict(
                    build_id=keep.id,
                    position=position,
                    name=row.name,
                    kind=row.kind,
                    username=row.username,
                    subject=row.subject,
                    role=row.role,
                    display_role=row.display_role,
                    attribution=row.attribution,
                    source_message_id=row.source_message_id,
                    alias_id=row.alias_id,
                    account_id=row.account_id,
                    account_source=row.account_source,
                )
            )
            position += 1
        if additions:
            await session.execute(insert(BuildCredit), additions)
            revision = (
                await session.execute(
                    update(Build)
                    .where(Build.id == keep.id)
                    .values(revision=Build.revision + 1, edited_time=Instant.now(), embedding=None)
                    .returning(Build.revision)
                )
            ).scalar_one()
            await publish_domain_event(session, BuildEdited(keep.id, revision))
