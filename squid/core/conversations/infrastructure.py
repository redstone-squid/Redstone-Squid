"""Conversation storage bound to the current transaction."""

from collections.abc import Callable, Sequence
from uuid import UUID

from sqlalchemy import BigInteger, Select, and_, case, cast, delete, exists, func, or_, select, union, update
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.infrastructure.names import history_actors
from squid.core.accounts.models import AccountIdentity
from squid.core.builds.domain.credits import CreditRole
from squid.core.builds.models import Build
from squid.core.conversations.domain import (
    Awaiting,
    Case,
    ConversationEntryAdded,
    ConversationState,
    ConversationTimeline,
    EntryKind,
    EventKind,
    ForumItem,
    ForumMessage,
    NewEntry,
    Subject,
    SubjectKind,
    TimelineEntry,
    WaitingCase,
)
from squid.core.conversations.models import (
    Conversation,
    ConversationDelivery,
    ConversationEntry,
    ConversationThread,
)
from squid.core.conversations.reasons import ReasonChoice
from squid.core.events.infrastructure.repository import publish_domain_event
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.models import PermissionGrant, PermissionRoleAssignment
from squid.core.persistence.paging import KeysetOrder
from squid.core.submissions.application.reviews import SubmissionStatus
from squid.core.submissions.models.reviews import BuildSubmission


async def _timeline_entries(
    session: AsyncSession, rows: Sequence[ConversationEntry], *, staff: bool
) -> tuple[TimelineEntry, ...]:
    def named(row: ConversationEntry) -> int | None:
        return None if row.signed_as_staff and not staff else row.author_account_id

    actors = await history_actors(session, {author for row in rows if (author := named(row))}, private=staff)
    return tuple(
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
    )


async def _build_submission(session: AsyncSession, build_id: int) -> UUID | None:
    return await session.scalar(
        select(BuildSubmission.id).where(BuildSubmission.build_id == build_id, BuildSubmission.edit_vote_id.is_(None))
    )


class PostgresConversations:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def append(self, subject: Subject, entry: NewEntry, *, forum_message: ForumMessage | None = None) -> int:
        """Add an entry and move the conversation's state, creating the conversation on first use.

        `forum_message` records an entry typed in the case forum as already posted there.
        """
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
        if forum_message is not None:
            session.add(
                ConversationDelivery(
                    entry_id=row.id, thread_id=forum_message.thread_id, message_id=forum_message.message_id
                )
            )
            await session.flush()
        return row.id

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
        return ConversationTimeline(
            ConversationState(conversation.awaiting, conversation.decision),
            await _timeline_entries(session, rows, staff=staff),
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

    async def waiting_on_staff(self, selector: PageSelector, page_size: int) -> Page[WaitingCase]:
        """Cases whose next entry is staff's, longest waiting first."""
        session = self._active_session()
        waits = (
            select(
                Conversation.id,
                Conversation.subject_kind,
                Conversation.subject_key,
                func.max(ConversationEntry.created_at).label("since"),
            )
            .join(ConversationEntry, ConversationEntry.conversation_id == Conversation.id)
            .where(Conversation.awaiting == Awaiting.STAFF, ConversationEntry.kind != EntryKind.NOTE)
            .group_by(Conversation.id)
            .subquery()
        )
        # CASE casts only the key of its own kind, so a build ID is never read as a UUID.
        build = waits.c.subject_kind == SubjectKind.BUILD
        submission = (
            select(waits.c.id, waits.c.since, BuildSubmission.id, BuildSubmission.build_id, ~build)
            .select_from(waits)
            .join(
                BuildSubmission,
                or_(
                    and_(
                        BuildSubmission.build_id == case((build, cast(waits.c.subject_key, BigInteger))),
                        BuildSubmission.edit_vote_id.is_(None),
                    ),
                    BuildSubmission.id == case((~build, cast(waits.c.subject_key, PG_UUID(as_uuid=True)))),
                ),
            )
        )
        total = await session.scalar(select(func.count()).select_from(submission.subquery()))
        page = await KeysetOrder("cases_waiting", waits.c.since, waits.c.id, descending=False).page(
            session, submission, selector, page_size=page_size, total=total or 0
        )
        items = tuple(
            WaitingCase(submission_id, build_id, edit, since) for _, since, submission_id, build_id, edit in page.items
        )
        return Page(items, page.total, page.next, page.prev)

    async def unanswered_changes(self, *, before: Instant, limit: int) -> tuple[Subject, ...]:
        """Cases whose requested changes nobody has answered since `before`, oldest first.

        Any message or event restarts the wait, so a staff reply also gives the author more time.
        """
        session = self._active_session()
        last = func.max(ConversationEntry.created_at)
        rows = await session.execute(
            select(Conversation.subject_kind, Conversation.subject_key)
            .join(ConversationEntry, ConversationEntry.conversation_id == Conversation.id)
            .where(
                Conversation.decision == EventKind.CHANGES_REQUESTED,
                ConversationEntry.kind != EntryKind.NOTE,
            )
            .group_by(Conversation.id, Conversation.subject_kind, Conversation.subject_key)
            .having(last < before)
            .order_by(last)
            .limit(limit)
        )
        return tuple(Subject(kind, key) for kind, key in rows)

    async def changes_requested(self, subject: Subject) -> bool:
        decision = await self._active_session().scalar(
            select(Conversation.decision).where(
                Conversation.subject_kind == subject.kind, Conversation.subject_key == subject.key
            )
        )
        return decision is EventKind.CHANGES_REQUESTED

    async def requested_changes(self, subject: Subject, *, staff: bool) -> TimelineEntry | None:
        """The latest request for changes, while it is the decision in force."""
        session = self._active_session()
        row = await session.scalar(
            select(ConversationEntry)
            .join(Conversation, Conversation.id == ConversationEntry.conversation_id)
            .where(
                Conversation.subject_kind == subject.kind,
                Conversation.subject_key == subject.key,
                Conversation.decision == EventKind.CHANGES_REQUESTED,
                ConversationEntry.event == EventKind.CHANGES_REQUESTED,
            )
            .order_by(ConversationEntry.id.desc())
            .limit(1)
        )
        return None if row is None else (await _timeline_entries(session, [row], staff=staff))[0]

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
            submission_id = await _build_submission(session, int(key))
        case = None if submission_id is None else await self.case(submission_id)
        return None if case is None else (case, row)

    async def sent_back_edit(self, build_id: int, account_id: int) -> Case | None:
        """The newest edit `account_id` proposed to `build_id` that staff sent back for changes."""
        submission_id = await self._active_session().scalar(
            select(BuildSubmission.id)
            .where(
                BuildSubmission.build_id == build_id,
                BuildSubmission.submitter_account_id == account_id,
                BuildSubmission.edit_vote_id.is_not(None),
                BuildSubmission.decision == SubmissionStatus.CHANGES_REQUESTED,
            )
            .order_by(BuildSubmission.submitted_at.desc())
            .limit(1)
        )
        return None if submission_id is None else await self.case(submission_id)

    async def build_case(self, build_id: int) -> Case | None:
        """The case of the submission that created `build_id`."""
        submission_id = await _build_submission(self._active_session(), build_id)
        return None if submission_id is None else await self.case(submission_id)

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


class PostgresCaseForum:
    """Which entries the case forum still lacks, and the posts and messages that mirror them."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session
        self._conversations = PostgresConversations(active_session)

    async def pending(self, *, since: Instant, limit: int) -> tuple[ForumItem, ...]:
        """Entries written since `since` and not yet posted, oldest first."""
        session = self._active_session()
        rows = (
            await session.execute(
                select(ConversationEntry, Conversation, ConversationThread.thread_id)
                .join(Conversation, Conversation.id == ConversationEntry.conversation_id)
                .outerjoin(ConversationThread, ConversationThread.conversation_id == Conversation.id)
                .where(
                    ConversationEntry.created_at >= since,
                    ~exists().where(ConversationDelivery.entry_id == ConversationEntry.id),
                )
                .order_by(ConversationEntry.id)
                .limit(limit)
            )
        ).all()
        entries = await _timeline_entries(session, [entry for entry, _, _ in rows], staff=True)
        items = []
        for (_, conversation, thread_id), entry in zip(rows, entries, strict=True):
            found = await self._conversations.entry(entry.id)
            if found is None:
                continue
            state = ConversationState(conversation.awaiting, conversation.decision)
            items.append(ForumItem(found[0], conversation.id, thread_id, state, entry))
        return tuple(items)

    async def open(self, subject: Subject) -> tuple[int, int | None]:
        """The conversation's ID, creating it empty if needed, and its post's thread if it has one."""
        session = self._active_session()
        await session.execute(
            insert(Conversation)
            .values(subject_kind=subject.kind, subject_key=subject.key)
            .on_conflict_do_nothing(constraint="conversations_subject_key")
        )
        conversation_id = await session.scalar(
            select(Conversation.id).where(
                Conversation.subject_kind == subject.kind, Conversation.subject_key == subject.key
            )
        )
        assert conversation_id is not None
        thread_id = await session.scalar(
            select(ConversationThread.thread_id).where(ConversationThread.conversation_id == conversation_id)
        )
        return conversation_id, thread_id

    async def attach(self, conversation_id: int, thread_id: int) -> int:
        """Record the conversation's post, returning the thread already recorded if another won."""
        session = self._active_session()
        await session.execute(
            insert(ConversationThread)
            .values(conversation_id=conversation_id, thread_id=thread_id)
            .on_conflict_do_nothing(index_elements=[ConversationThread.conversation_id])
        )
        recorded = await session.scalar(
            select(ConversationThread.thread_id).where(ConversationThread.conversation_id == conversation_id)
        )
        assert recorded is not None
        return recorded

    async def claim(self, entry_id: int, thread_id: int) -> bool:
        """Record that the entry is about to be sent; False when it already was."""
        inserted = await self._active_session().scalar(
            insert(ConversationDelivery)
            .values(entry_id=entry_id, thread_id=thread_id)
            .on_conflict_do_nothing(index_elements=[ConversationDelivery.entry_id])
            .returning(ConversationDelivery.entry_id)
        )
        return inserted is not None

    async def unsent(self, *, older_than: Instant, limit: int) -> tuple[int, ...]:
        """Entries claimed before `older_than` that Discord never confirmed, to send again."""
        return tuple(
            (
                await self._active_session().scalars(
                    select(ConversationDelivery.entry_id)
                    .where(ConversationDelivery.message_id.is_(None), ConversationDelivery.created_at < older_than)
                    .order_by(ConversationDelivery.entry_id)
                    .limit(limit)
                )
            ).all()
        )

    async def release(self, entry_ids: Sequence[int]) -> None:
        """Forget unconfirmed claims so `pending` offers their entries again."""
        await self._active_session().execute(
            delete(ConversationDelivery).where(
                ConversationDelivery.entry_id.in_(entry_ids), ConversationDelivery.message_id.is_(None)
            )
        )

    async def delivered(self, entry_id: int, message_id: int) -> None:
        await self._active_session().execute(
            update(ConversationDelivery).where(ConversationDelivery.entry_id == entry_id).values(message_id=message_id)
        )

    async def rewrite_note(self, message_id: int, author_account_id: int, body: str) -> None:
        """Change the note an author typed as a forum message."""
        await self._active_session().execute(
            update(ConversationEntry)
            .where(
                ConversationEntry.id.in_(self._notes([message_id])),
                ConversationEntry.author_account_id == author_account_id,
            )
            .values(body=body)
        )

    async def delete_notes(self, message_ids: Sequence[int]) -> None:
        """Delete the notes these forum messages hold. Other entries' messages are only copies."""
        await self._active_session().execute(
            delete(ConversationEntry).where(ConversationEntry.id.in_(self._notes(message_ids)))
        )

    @staticmethod
    def _notes(message_ids: Sequence[int]) -> Select[int]:
        return (
            select(ConversationEntry.id)
            .join(ConversationDelivery, ConversationDelivery.entry_id == ConversationEntry.id)
            .where(ConversationDelivery.message_id.in_(message_ids), ConversationEntry.kind == EntryKind.NOTE)
        )

    async def submission_for_thread(self, thread_id: int) -> UUID | None:
        """The submission whose conversation a forum post mirrors."""
        session = self._active_session()
        row = (
            await session.execute(
                select(Conversation.subject_kind, Conversation.subject_key)
                .join(ConversationThread, ConversationThread.conversation_id == Conversation.id)
                .where(ConversationThread.thread_id == thread_id)
            )
        ).one_or_none()
        if row is None:
            return None
        kind, key = row
        if kind == SubjectKind.BUILD_EDIT:
            return UUID(key)
        return await _build_submission(session, int(key))

    async def staff_candidates(self) -> dict[int, int]:
        """Accounts granted anything outside a guild, by account ID, with their newest Discord ID.

        Only these can hold a permission everywhere, so the caller checks each one.
        """
        session = self._active_session()
        accounts = union(
            select(PermissionGrant.subject_account_id.label("account_id")).where(
                PermissionGrant.subject_account_id.is_not(None), PermissionGrant.scope_guild_id.is_(None)
            ),
            select(PermissionRoleAssignment.subject_account_id).where(
                PermissionRoleAssignment.subject_account_id.is_not(None),
                PermissionRoleAssignment.scope_guild_id.is_(None),
            ),
        ).subquery()
        rows = await session.execute(
            select(AccountIdentity.account_id, AccountIdentity.subject)
            .where(
                AccountIdentity.account_id.in_(select(accounts.c.account_id)),
                AccountIdentity.provider == IdentityProvider.DISCORD,
            )
            .order_by(AccountIdentity.account_id, AccountIdentity.verified_at.desc(), AccountIdentity.id.desc())
            .distinct(AccountIdentity.account_id)
        )
        return {account_id: int(subject) for account_id, subject in rows}
