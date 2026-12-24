"""Conversation storage bound to the current transaction."""

from collections.abc import Callable, Sequence
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Select,
    SQLColumnExpression,
    and_,
    delete,
    exists,
    func,
    or_,
    select,
    union,
    update,
)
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
    ConversationTimeline,
    EntryKind,
    EventKind,
    ForumItem,
    ForumMessage,
    NewEntry,
    Subject,
    TimelineEntry,
    WaitingCase,
)
from squid.core.conversations.models import (
    CaseStaffRoleHolder,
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


def _submission_of(
    build_id: SQLColumnExpression[int], edit_submission_id: SQLColumnExpression[UUID | None]
) -> ColumnElement[bool]:
    """Join a conversation to its submission: the proposed edit, or the one that created the build.

    Builds imported without a submitter have no submission, so their conversations join nothing.
    """
    return and_(
        BuildSubmission.build_id == build_id,
        or_(
            BuildSubmission.id == edit_submission_id,
            and_(edit_submission_id.is_(None), BuildSubmission.edit_vote_id.is_(None)),
        ),
    )


CASE_SUBMISSION = _submission_of(Conversation.build_id, Conversation.edit_submission_id)
_OPEN = (SubmissionStatus.PENDING, SubmissionStatus.CHANGES_REQUESTED)


async def _create(session: AsyncSession, subject: Subject) -> None:
    await session.execute(
        insert(Conversation)
        .values(build_id=subject.build_id, edit_submission_id=subject.edit_submission_id)
        .on_conflict_do_nothing()
    )


class PostgresConversations:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def append(self, subject: Subject, entry: NewEntry, *, forum_message: ForumMessage | None = None) -> int:
        """Add an entry and move the conversation's state, creating the conversation on first use.

        `forum_message` records an entry typed in the case forum as already posted there.
        """
        session = self._active_session()
        await _create(session, subject)
        conversation, status = (
            await session.execute(
                select(Conversation, BuildSubmission.decision)
                .outerjoin(BuildSubmission, CASE_SUBMISSION)
                .where(Conversation.about(subject))
                .with_for_update(of=Conversation)
            )
        ).one()
        conversation.awaiting = entry.awaiting_after(conversation.awaiting, settled=status not in _OPEN)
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

    async def timeline(self, subject: Subject, *, staff: bool, as_staff: bool) -> ConversationTimeline:
        """Read every entry oldest first. Participants see no notes, nor who signed as Staff.

        `as_staff` says the viewer writes as staff rather than as a participant.
        """
        session = self._active_session()
        conversation = await session.scalar(select(Conversation).where(Conversation.about(subject)))
        if conversation is None:
            return ConversationTimeline(None, (), notes=staff, as_staff=as_staff)
        query = select(ConversationEntry).where(ConversationEntry.conversation_id == conversation.id)
        if not staff:
            query = query.where(ConversationEntry.kind != EntryKind.NOTE)
        rows = (await session.scalars(query.order_by(ConversationEntry.id))).all()
        entries = await _timeline_entries(session, rows, staff=staff)
        return ConversationTimeline(conversation.awaiting, entries, notes=staff, as_staff=as_staff)

    async def unanswered(self, subject: Subject) -> int:
        """Lock the conversation and count participant messages since staff last wrote."""
        session = self._active_session()
        conversation_id = await session.scalar(
            select(Conversation.id).where(Conversation.about(subject)).with_for_update()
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
            .where(Conversation.about(subject), ConversationEntry.kind == EntryKind.EVENT)
            .order_by(ConversationEntry.id.desc())
            .limit(1)
        )

    async def waiting_on_staff(self, selector: PageSelector, page_size: int) -> Page[WaitingCase]:
        """Cases whose next entry is staff's, longest waiting first.

        A closed case waits only when a message ended it. A vote, a withdrawal or a newer
        revision can close one that last changed hands with a resubmission or reopening.
        """
        session = self._active_session()
        latest = (
            select(
                Conversation.id,
                Conversation.build_id,
                Conversation.edit_submission_id,
                ConversationEntry.kind,
                ConversationEntry.created_at.label("since"),
            )
            .join(ConversationEntry, ConversationEntry.conversation_id == Conversation.id)
            .where(Conversation.awaiting == Awaiting.STAFF, ConversationEntry.kind != EntryKind.NOTE)
            .distinct(Conversation.id)
            .order_by(Conversation.id, ConversationEntry.id.desc())
            .subquery()
        )
        submission = (
            select(
                latest.c.id,
                latest.c.since,
                BuildSubmission.id,
                BuildSubmission.build_id,
                latest.c.edit_submission_id.is_not(None),
            )
            .select_from(latest)
            .join(BuildSubmission, _submission_of(latest.c.build_id, latest.c.edit_submission_id))
            .where(or_(latest.c.kind == EntryKind.MESSAGE, BuildSubmission.decision.in_(_OPEN)))
        )
        total = await session.scalar(select(func.count()).select_from(submission.subquery()))
        page = await KeysetOrder("cases_waiting", latest.c.since, latest.c.id, descending=False).page(
            session, submission, selector, page_size=page_size, total=total or 0
        )
        items = tuple(
            WaitingCase(submission_id, build_id, edit, since) for _, since, submission_id, build_id, edit in page.items
        )
        return Page(items, page.total, page.next, page.prev)

    async def unanswered_changes(self, *, before: Instant, limit: int) -> tuple[Subject, ...]:
        """Cases sent back for changes where staff had the last word before `before`, oldest first.

        The wait runs only while the case waits on its author, so an author's question never
        times out their own case. Notes do not count as staff's word.
        """
        session = self._active_session()
        last = func.max(ConversationEntry.created_at)
        rows = await session.execute(
            select(Conversation.build_id, Conversation.edit_submission_id)
            .join(BuildSubmission, CASE_SUBMISSION)
            .join(ConversationEntry, ConversationEntry.conversation_id == Conversation.id)
            .where(
                Conversation.awaiting == Awaiting.AUTHOR,
                BuildSubmission.decision == SubmissionStatus.CHANGES_REQUESTED,
                ConversationEntry.kind != EntryKind.NOTE,
            )
            .group_by(Conversation.id)
            .having(last < before)
            .order_by(last)
            .limit(limit)
        )
        return tuple(Subject(build_id, edit) for build_id, edit in rows)

    async def changes_requested(self, subject: Subject) -> bool:
        """Whether the subject's submission is waiting on its author for changes."""
        decision = await self._active_session().scalar(
            select(BuildSubmission.decision).join(Conversation, CASE_SUBMISSION).where(Conversation.about(subject))
        )
        return decision == SubmissionStatus.CHANGES_REQUESTED

    async def awaits_resubmission(self, subject: Subject, revision: int) -> bool:
        """Whether staff's latest event asked for changes to an earlier revision, so this one answers it."""
        latest = await self.latest_event(subject)
        return (
            latest is not None
            and latest.event is EventKind.CHANGES_REQUESTED
            and (latest.revision is None or latest.revision < revision)
        )

    async def requested_changes(self, subject: Subject, *, staff: bool) -> TimelineEntry | None:
        """The latest request for changes, while it is the decision in force."""
        session = self._active_session()
        row = await session.scalar(
            select(ConversationEntry)
            .join(Conversation, Conversation.id == ConversationEntry.conversation_id)
            .join(BuildSubmission, CASE_SUBMISSION)
            .where(
                Conversation.about(subject),
                BuildSubmission.decision == SubmissionStatus.CHANGES_REQUESTED,
                ConversationEntry.event == EventKind.CHANGES_REQUESTED,
            )
            .order_by(ConversationEntry.id.desc())
            .limit(1)
        )
        return None if row is None else (await _timeline_entries(session, [row], staff=staff))[0]

    async def entry(self, entry_id: int) -> tuple[Case, ConversationEntry] | None:
        """An entry and the case it belongs to; None when the build has no submission."""
        found = (
            await self._active_session().execute(
                select(BuildSubmission.id, ConversationEntry)
                .join(Conversation, Conversation.id == ConversationEntry.conversation_id)
                .join(BuildSubmission, CASE_SUBMISSION)
                .where(ConversationEntry.id == entry_id)
            )
        ).one_or_none()
        if found is None:
            return None
        submission_id, row = found
        case = await self.case(submission_id)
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
        subject = Subject(row.build_id, None if row.edit_vote_id is None else submission_id)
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
                select(ConversationEntry, Conversation, ConversationThread.thread_id, BuildSubmission.id)
                .join(Conversation, Conversation.id == ConversationEntry.conversation_id)
                .join(BuildSubmission, CASE_SUBMISSION)
                .outerjoin(ConversationThread, ConversationThread.conversation_id == Conversation.id)
                .where(
                    ConversationEntry.created_at >= since,
                    ~exists().where(ConversationDelivery.entry_id == ConversationEntry.id),
                )
                .order_by(ConversationEntry.id)
                .limit(limit)
            )
        ).all()
        entries = await _timeline_entries(session, [entry for entry, *_ in rows], staff=True)
        cases: dict[UUID, Case | None] = {}
        items = []
        for (_, conversation, thread_id, submission_id), entry in zip(rows, entries, strict=True):
            if submission_id not in cases:
                cases[submission_id] = await self._conversations.case(submission_id)
            if (case := cases[submission_id]) is not None:
                items.append(ForumItem(case, conversation.id, thread_id, conversation.awaiting, entry))
        return tuple(items)

    async def open(self, subject: Subject) -> tuple[int, int | None]:
        """The conversation's ID, creating it empty if needed, and its post's thread if it has one."""
        session = self._active_session()
        await _create(session, subject)
        conversation_id = await session.scalar(select(Conversation.id).where(Conversation.about(subject)))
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

    async def detach(self, thread_id: int) -> None:
        await self._active_session().execute(
            delete(ConversationThread).where(ConversationThread.thread_id == thread_id)
        )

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
        return await self._active_session().scalar(
            select(BuildSubmission.id)
            .join(Conversation, CASE_SUBMISSION)
            .join(ConversationThread, ConversationThread.conversation_id == Conversation.id)
            .where(ConversationThread.thread_id == thread_id)
        )

    async def role_holders(self, role_id: int) -> frozenset[int]:
        query = select(CaseStaffRoleHolder.discord_user_id).where(CaseStaffRoleHolder.role_id == role_id)
        return frozenset(await self._active_session().scalars(query))

    async def set_role_holder(self, role_id: int, discord_user_id: int, *, holds: bool) -> None:
        await self._active_session().execute(
            insert(CaseStaffRoleHolder)
            .values(role_id=role_id, discord_user_id=discord_user_id)
            .on_conflict_do_nothing()
            if holds
            else delete(CaseStaffRoleHolder).where(
                CaseStaffRoleHolder.role_id == role_id, CaseStaffRoleHolder.discord_user_id == discord_user_id
            )
        )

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
