"""Conversation storage bound to the current transaction."""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.accounts.infrastructure.names import history_actors
from squid.core.builds.domain.credits import CreditRole
from squid.core.builds.models import Build
from squid.core.conversations.domain import (
    Case,
    ConversationEntryAdded,
    ConversationState,
    ConversationTimeline,
    EntryKind,
    EventKind,
    NewEntry,
    Subject,
    SubjectKind,
    TimelineEntry,
)
from squid.core.conversations.models import Conversation, ConversationEntry
from squid.core.conversations.reasons import ReasonChoice
from squid.core.events.infrastructure.repository import publish_domain_event
from squid.core.submissions.models.reviews import BuildSubmission


class PostgresConversations:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def append(self, subject: Subject, entry: NewEntry) -> None:
        """Add an entry and move the conversation's state, creating the conversation on first use."""
        session = self._active_session()
        await session.execute(
            insert(Conversation)
            .values(subject_kind=subject.kind, subject_key=subject.key)
            .on_conflict_do_nothing(constraint="conversations_subject_key")
        )
        conversation = await session.scalar(
            select(Conversation)
            .where(Conversation.subject_kind == subject.kind, Conversation.subject_key == subject.key)
            .with_for_update()
        )
        assert conversation is not None
        state = ConversationState(conversation.awaiting, conversation.decision).after(
            entry.kind, event=entry.event, from_staff=entry.from_staff
        )
        conversation.awaiting, conversation.decision = state.awaiting, state.decision
        conversation.updated_at = Instant.now()
        row = ConversationEntry(
            conversation_id=conversation.id,
            kind=entry.kind,
            event=entry.event,
            author_account_id=entry.author_account_id,
            from_staff=entry.from_staff,
            signed_as_staff=entry.signed_as_staff,
            body=entry.body,
            reasons=[choice.model_dump(mode="json", exclude_defaults=True) for choice in entry.reasons],
            revision=entry.revision,
        )
        session.add(row)
        await session.flush()
        await publish_domain_event(session, ConversationEntryAdded(conversation.id, row.id))

    async def timeline(self, subject: Subject, *, staff: bool) -> ConversationTimeline:
        """Read every entry oldest first. Participants see no notes, nor who signed as Staff."""
        session = self._active_session()
        conversation = await session.scalar(
            select(Conversation).where(
                Conversation.subject_kind == subject.kind, Conversation.subject_key == subject.key
            )
        )
        if conversation is None:
            return ConversationTimeline(ConversationState(), ())
        query = select(ConversationEntry).where(ConversationEntry.conversation_id == conversation.id)
        if not staff:
            query = query.where(ConversationEntry.kind != EntryKind.NOTE)
        rows = (await session.scalars(query.order_by(ConversationEntry.id))).all()

        def named(row: ConversationEntry) -> int | None:
            return None if row.signed_as_staff and not staff else row.author_account_id

        actors = await history_actors(session, {author for row in rows if (author := named(row))}, private=staff)
        return ConversationTimeline(
            ConversationState(conversation.awaiting, conversation.decision),
            tuple(
                TimelineEntry(
                    id=row.id,
                    kind=row.kind,
                    created_at=row.created_at,
                    author=actors.get(author) if (author := named(row)) else None,
                    from_staff=row.from_staff,
                    signed_as_staff=row.signed_as_staff,
                    event=row.event,
                    body=row.body,
                    reasons=tuple(ReasonChoice.model_validate(reason) for reason in row.reasons),
                    revision=row.revision,
                )
                for row in rows
            ),
        )

    async def unanswered(self, subject: Subject) -> int:
        """Lock the conversation and count participant messages since staff last wrote."""
        session = self._active_session()
        conversation_id = await session.scalar(
            select(Conversation.id)
            .where(Conversation.subject_kind == subject.kind, Conversation.subject_key == subject.key)
            .with_for_update()
        )
        if conversation_id is None:
            return 0
        entries = select(ConversationEntry.id).where(ConversationEntry.conversation_id == conversation_id)
        last_staff = entries.where(ConversationEntry.from_staff.is_(True)).with_only_columns(
            func.coalesce(func.max(ConversationEntry.id), 0)
        )
        count = await session.scalar(
            entries.where(
                ConversationEntry.kind == EntryKind.MESSAGE,
                ConversationEntry.from_staff.is_(False),
                ConversationEntry.id > last_staff.scalar_subquery(),
            ).with_only_columns(func.count())
        )
        return count or 0

    async def latest_event(self, subject: Subject) -> ConversationEntry | None:
        return await self._active_session().scalar(
            select(ConversationEntry)
            .join(Conversation, Conversation.id == ConversationEntry.conversation_id)
            .where(
                Conversation.subject_kind == subject.kind,
                Conversation.subject_key == subject.key,
                ConversationEntry.kind == EntryKind.EVENT,
            )
            .order_by(ConversationEntry.id.desc())
            .limit(1)
        )

    async def changes_requested(self, subject: Subject) -> bool:
        decision = await self._active_session().scalar(
            select(Conversation.decision).where(
                Conversation.subject_kind == subject.kind, Conversation.subject_key == subject.key
            )
        )
        return decision is EventKind.CHANGES_REQUESTED

    async def entry(self, entry_id: int) -> tuple[Case, ConversationEntry] | None:
        """An entry and the case it belongs to; None once its submission is gone."""
        session = self._active_session()
        found = (
            await session.execute(
                select(Conversation.subject_kind, Conversation.subject_key, ConversationEntry)
                .join(ConversationEntry, ConversationEntry.conversation_id == Conversation.id)
                .where(ConversationEntry.id == entry_id)
            )
        ).one_or_none()
        if found is None:
            return None
        kind, key, row = found
        if kind == SubjectKind.BUILD_EDIT:
            submission_id = UUID(key)
        else:
            submission_id = await session.scalar(
                select(BuildSubmission.id).where(
                    BuildSubmission.build_id == int(key), BuildSubmission.edit_vote_id.is_(None)
                )
            )
        case = None if submission_id is None else await self.case(submission_id)
        return None if case is None else (case, row)

    async def case(self, submission_id: UUID) -> Case | None:
        session = self._active_session()
        row = (
            await session.execute(
                select(
                    BuildSubmission.build_id,
                    BuildSubmission.edit_vote_id,
                    BuildSubmission.submitter_account_id,
                    Build.submitter_account_id.label("build_submitter"),
                )
                .join(Build, Build.id == BuildSubmission.build_id)
                .where(BuildSubmission.id == submission_id)
            )
        ).one_or_none()
        if row is None:
            return None
        credited = func.build_credit_accounts(row.build_id).table_valued("account_id", "role")
        creators = await session.scalars(
            select(credited.c.account_id).where(credited.c.role == CreditRole.CREATOR.value)
        )
        participants = {row.submitter_account_id, row.build_submitter, *creators.all()} - {None}
        subject = Subject.build(row.build_id) if row.edit_vote_id is None else Subject.edit(submission_id)
        return Case(subject, submission_id, row.build_id, frozenset(participants))
