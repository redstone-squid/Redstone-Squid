"""Conversation storage bound to the current transaction."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import (
    ColumnElement,
    Select,
    SQLColumnExpression,
    Uuid,
    and_,
    delete,
    exists,
    func,
    literal,
    or_,
    select,
    union,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import AccountIdentity
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import CreditRole
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.infrastructure.history import BuildHistoryQueries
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
    OutdatedVote,
    ReviewVersion,
    Subject,
    TimelineEntry,
)
from squid.core.conversations.models import (
    CaseStaffRoleHolder,
    Conversation,
    ConversationDelivery,
    ConversationEntry,
    ConversationThread,
)
from squid.core.conversations.reasons import ReasonChoice
from squid.core.creators.infrastructure.attribution import credit_creators
from squid.core.creators.infrastructure.names import history_actors
from squid.core.errors import NotFoundError
from squid.core.events.infrastructure.repository import publish_domain_event
from squid.core.permissions.models import PermissionGrant, PermissionRoleAssignment
from squid.core.submissions.application.reviews import SubmissionStatus
from squid.core.submissions.domain.changes import SubmissionChange
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.voting.domain import VoteStatus
from squid.core.voting.models import BuildVoteSession, Vote, VoteSession, VoteSessionOption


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
            field=row.field,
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


def replied_submission() -> ColumnElement[bool]:
    """Whether staff owe the submission's author the next entry.

    A closed case waits only when a message ended it. A vote, a withdrawal or a newer revision
    can close one that last changed hands with a resubmission or reopening.
    """
    latest = (
        select(ConversationEntry.kind)
        .where(ConversationEntry.conversation_id == Conversation.id, ConversationEntry.kind != EntryKind.NOTE)
        .order_by(ConversationEntry.id.desc())
        .limit(1)
        .correlate(Conversation)
        .scalar_subquery()
    )
    return (
        select(Conversation.id)
        .where(
            CASE_SUBMISSION,
            Conversation.awaiting == Awaiting.STAFF,
            or_(latest == EntryKind.MESSAGE, and_(latest.is_not(None), BuildSubmission.decision.in_(_OPEN))),
        )
        .correlate(BuildSubmission)
        .exists()
    )


async def _create(session: AsyncSession, subject: Subject) -> None:
    await session.execute(
        insert(Conversation)
        .values(build_id=subject.build_id, edit_submission_id=subject.edit_submission_id)
        .on_conflict_do_nothing()
    )


@dataclass(frozen=True, slots=True)
class EditHistory:
    """The edits in a conversation, grouped into the versions they made."""

    edits: Sequence[Sequence[ConversationEntry]]
    """One group for each version after the first."""
    numbers: Mapping[int, int]
    """Each entry's version."""
    steps: Sequence[tuple[Mapping[str, JsonValue], Mapping[str, JsonValue]]]
    """What each group found and left, by field."""
    proposal: bool
    """Whether this is a proposed edit, whose steps name only the fields either round changes."""
    reviews: Sequence[BuildVoteSession]

    @property
    def superseded(self) -> frozenset[int]:
        """Edits folded into the same person's next one."""
        return frozenset(row.id for group in self.edits for row in group[:-1])

    def changes(self, entry_id: int) -> tuple[SubmissionChange, ...]:
        for group, (old, new) in zip(self.edits, self.steps, strict=False):
            if group[-1].id == entry_id:
                return SubmissionChange.between(old, new)
        return ()

    def since(self, number: int) -> tuple[SubmissionChange, ...]:
        """What changed from version `number` to the latest."""
        later = self.steps[number - 1 :]
        if not later:
            return ()
        if not self.proposal:
            return SubmissionChange.between(later[0][0], later[-1][1])
        old: dict[str, JsonValue] = {}
        new: dict[str, JsonValue] = {}
        for before, after in later:
            old = {**before, **old}
            new |= after
        return SubmissionChange.between(old, new)

    def reviewed(self, review: BuildVoteSession) -> int:
        """The version a round of voting was about."""
        if self.proposal:
            return self.reviews.index(review) + 1
        revision = review.reviewed_revision or 0
        return 1 + sum((group[0].revision or 0) <= revision for group in self.edits)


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
            field=entry.field,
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

    async def record_edit(self, build: Build, account_id: int) -> None:
        """Record an account's saved edit while `build` is under review; otherwise do nothing.

        An edit by the build's maintainers or submitter answers a request for changes. Staff who
        fix something themselves leave the request with the author.
        """
        if build.submission_status is not BuildStatus.PENDING:
            return
        subject = Subject(build.id)
        case = await self.build_case(build.id)
        participant = case is not None and account_id in case.participants
        answers = participant and await self.changes_requested(subject)
        await self.append(
            subject,
            NewEntry(
                kind=EntryKind.EVENT,
                event=EventKind.RESUBMITTED if answers else EventKind.EDITED,
                author_account_id=account_id,
                from_staff=not participant,
                revision=build.revision,
            ),
        )

    async def timeline(
        self, subject: Subject, *, staff: bool, as_staff: bool, viewer: int | None = None
    ) -> ConversationTimeline:
        """Read every entry oldest first, with the versions the edits among them made.

        Participants see no notes, nor who signed as Staff. `as_staff` says the viewer writes as
        staff rather than as a participant. `viewer` is the account whose outdated vote to find.
        """
        session = self._active_session()
        conversation = await session.scalar(select(Conversation).where(Conversation.about(subject)))
        rows = (
            ()
            if conversation is None
            else (
                await session.scalars(
                    select(ConversationEntry)
                    .where(ConversationEntry.conversation_id == conversation.id)
                    .order_by(ConversationEntry.id)
                )
            ).all()
        )
        submission = await session.scalar(
            select(BuildSubmission).where(
                _submission_of(literal(subject.build_id), literal(subject.edit_submission_id, Uuid()))
            )
        )
        rounds = (
            await session.execute(
                select(BuildVoteSession, VoteSession.status)
                .join(VoteSession, VoteSession.id == BuildVoteSession.vote_session_id)
                .where(
                    BuildVoteSession.build_id == subject.build_id,
                    BuildVoteSession.submission_id == (submission.id if submission else None),
                )
                .order_by(BuildVoteSession.vote_session_id)
            )
        ).all()
        history = await self._history(subject, rows, [review for review, _ in rounds])
        visible = [row for row in rows if staff or row.kind != EntryKind.NOTE]
        entries = tuple(
            replace(entry, version=history.numbers[entry.id], changes=history.changes(entry.id))
            for entry in await _timeline_entries(
                session, [row for row in visible if row.id not in history.superseded], staff=staff
            )
        )
        if submission is None:
            return ConversationTimeline(
                conversation.awaiting if conversation else None, entries, notes=staff, as_staff=as_staff
            )
        authors = [submission.submitter_account_id, *(edits[-1].author_account_id for edits in history.edits)]
        actors = await history_actors(session, {author for author in authors if author is not None}, private=staff)
        dates = [submission.submitted_at, *(edits[-1].created_at for edits in history.edits)]
        return ConversationTimeline(
            conversation.awaiting if conversation else None,
            entries,
            notes=staff,
            as_staff=as_staff,
            versions=tuple(
                ReviewVersion(
                    number=number,
                    created_at=date,
                    author=None if author is None else actors.get(author),
                    since=history.since(number),
                )
                for number, (author, date) in enumerate(zip(authors, dates, strict=True), start=1)
            ),
            outdated_vote=None
            if viewer is None
            else await self._outdated_vote(
                viewer,
                {review.vote_session_id: history.reviewed(review) for review, _ in rounds},
                current=next((review.vote_session_id for review, status in rounds if status is VoteStatus.OPEN), None),
            ),
        )

    async def _history(
        self, subject: Subject, rows: Sequence[ConversationEntry], reviews: Sequence[BuildVoteSession]
    ) -> EditHistory:
        """Group the edits among `rows` into versions and find what each one said."""
        edits: list[list[ConversationEntry]] = []
        numbers: dict[int, int] = {}
        previous: ConversationEntry | None = None
        for row in rows:
            if row.event in (EventKind.EDITED, EventKind.RESUBMITTED):
                if (
                    previous is not None
                    and edits
                    and previous is edits[-1][-1]
                    and row.author_account_id is not None
                    and row.author_account_id == previous.author_account_id
                ):
                    edits[-1].append(row)
                else:
                    edits.append([row])
            numbers[row.id] = len(edits) + 1
            previous = row
        if subject.edit_submission_id is None:
            states = await BuildHistoryQueries(self._active_session).reviewed_states(
                subject.build_id, {row.revision for group in edits for row in group if row.revision is not None}
            )
            steps = [
                (
                    states.get(group[0].revision or 0, ({}, {}))[0],
                    states.get(group[-1].revision or 0, ({}, {}))[1],
                )
                for group in edits
            ]
        else:
            # Each round proposed its own changes to the same build, so what one round left alone
            # still has the value the other round would have replaced.
            proposals = [{str(field): (old, new) for field, old, new in review.changes} for review in reviews]
            steps = []
            for old, new in pairwise(proposals):
                fields = dict.fromkeys((*old, *new))
                steps.append(
                    (
                        {field: old[field][1] if field in old else new[field][0] for field in fields},
                        {field: new[field][1] if field in new else old[field][0] for field in fields},
                    )
                )
            steps = steps[: len(edits)]
        return EditHistory(edits, numbers, steps, proposal=subject.edit_submission_id is not None, reviews=reviews)

    async def _outdated_vote(
        self, account_id: int, versions: Mapping[int, int], *, current: int | None
    ) -> OutdatedVote | None:
        """The account's latest vote on a closed round, unless it has voted in the open one."""
        if current is None:
            return None
        row = (
            await self._active_session().execute(
                select(Vote.vote_session_id, VoteSessionOption.choice)
                .join(
                    VoteSessionOption,
                    and_(
                        VoteSessionOption.vote_session_id == Vote.vote_session_id,
                        VoteSessionOption.identifier == Vote.option_identifier,
                    ),
                )
                .where(Vote.account_id == account_id, Vote.vote_session_id.in_(versions))
                .order_by(Vote.vote_session_id.desc())
                .limit(1)
            )
        ).one_or_none()
        if row is None or row.vote_session_id == current or versions[row.vote_session_id] >= versions[current]:
            return None
        return OutdatedVote(versions[row.vote_session_id], row.choice)

    async def category(self, subject: Subject) -> BuildKind:
        category = await self._active_session().scalar(select(Build.category).where(Build.id == subject.build_id))
        if category is None:
            raise NotFoundError
        return BuildKind(category)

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

    async def unanswered_changes(self, *, before: Instant, limit: int) -> tuple[Subject, ...]:
        """Cases sent back for changes where staff had the last word before `before`, oldest first.

        The wait runs only while the case waits on its author, so an author's question never
        times out their own case. Notes and edits do not count as staff's word.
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
                ConversationEntry.event.is_distinct_from(EventKind.EDITED),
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
        credited = credit_creators(row.build_id)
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
