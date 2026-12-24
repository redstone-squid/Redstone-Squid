"""Read a submission's conversation and write to it, as a participant or as staff."""

from collections.abc import Sequence
from typing import Protocol
from uuid import UUID

from whenever import Instant

from squid.core.actors import Actor, UserActor
from squid.core.conversations.domain import (
    MESSAGE_LIMIT,
    UNANSWERED_LIMIT,
    Case,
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
from squid.core.conversations.errors import AwaitingStaffError
from squid.core.errors import AuthorizationError, NotFoundError, ValidationError
from squid.core.i18n import tr
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_DISCUSS
from squid.core.unit_of_work import UnitOfWorkFactory


class ConversationRepository(Protocol):
    async def append(self, subject: Subject, entry: NewEntry, *, forum_message: ForumMessage | None = None) -> int: ...

    async def timeline(self, subject: Subject, *, staff: bool, as_staff: bool) -> ConversationTimeline: ...

    async def changes_requested(self, subject: Subject) -> bool: ...

    async def awaits_resubmission(self, subject: Subject, revision: int) -> bool: ...

    async def requested_changes(self, subject: Subject, *, staff: bool) -> TimelineEntry | None: ...

    async def unanswered_changes(self, *, before: Instant, limit: int) -> tuple[Subject, ...]: ...

    async def waiting_on_staff(self, selector: PageSelector, page_size: int) -> Page[WaitingCase]: ...

    async def unanswered(self, subject: Subject) -> int: ...

    async def case(self, submission_id: UUID) -> Case | None: ...

    async def build_case(self, build_id: int) -> Case | None: ...

    async def sent_back_edit(self, build_id: int, account_id: int) -> Case | None: ...


class CaseForumRepository(Protocol):
    async def pending(self, *, since: Instant, limit: int) -> tuple[ForumItem, ...]: ...

    async def open(self, subject: Subject) -> tuple[int, int | None]: ...

    async def attach(self, conversation_id: int, thread_id: int) -> int: ...

    async def detach(self, thread_id: int) -> None: ...

    async def claim(self, entry_id: int, thread_id: int) -> bool: ...

    async def unsent(self, *, older_than: Instant, limit: int) -> tuple[int, ...]: ...

    async def release(self, entry_ids: Sequence[int]) -> None: ...

    async def delivered(self, entry_id: int, message_id: int) -> None: ...

    async def submission_for_thread(self, thread_id: int) -> UUID | None: ...

    async def rewrite_note(self, message_id: int, author_account_id: int, body: str) -> None: ...

    async def delete_notes(self, message_ids: Sequence[int]) -> None: ...

    async def staff_candidates(self) -> dict[int, int]: ...

    async def role_holders(self, role_id: int) -> frozenset[int]: ...

    async def set_role_holder(self, role_id: int, discord_user_id: int, *, holds: bool) -> None: ...


class ConversationUnitOfWork(PermissionUnitOfWork, Protocol):
    @property
    def conversations(self) -> ConversationRepository: ...

    @property
    def case_forum(self) -> CaseForumRepository: ...


def message_body(text: str | None) -> str | None:
    """Strip a message, None when blank.

    Raises:
        ValidationError: It is longer than `MESSAGE_LIMIT`.
    """
    body = (text or "").strip() or None
    if body is not None and len(body) > MESSAGE_LIMIT:
        raise ValidationError(tr(t"conversation-too-long = Keep messages to {MESSAGE_LIMIT} characters."))
    return body


class Conversations:
    """A submission's conversation, open to its participants and to staff who may discuss submissions.

    A participant is anyone who maintains the build or submitted the version. A participant who
    is also staff writes as a participant.
    """

    def __init__(
        self, uow_factory: UnitOfWorkFactory[ConversationUnitOfWork], permissions: PermissionService, *, actor: Actor
    ) -> None:
        self._uow_factory = uow_factory
        self._permissions = permissions
        self._actor = actor

    async def timeline(self, submission_id: UUID) -> ConversationTimeline:
        async with self._uow_factory() as uow:
            subject, participant, staff = await self._access(uow, await uow.conversations.case(submission_id))
            return await uow.conversations.timeline(subject, staff=staff, as_staff=staff and not participant)

    async def requested_changes(self, build_id: int) -> TimelineEntry | None:
        """The decision asking for changes while it stands, so the build's edit form can show
        what to fix: on the caller's own edit to `build_id` if staff sent one back, otherwise on
        the new build. None once the author resubmits or staff decide otherwise.

        Raises:
            NotFoundError: The build has no submission, or the caller can neither take part nor discuss it.
        """
        async with self._uow_factory() as uow:
            account_id = self._actor.linked_account_id
            edit = None if account_id is None else await uow.conversations.sent_back_edit(build_id, account_id)
            case = edit or await uow.conversations.build_case(build_id)
            subject, _, staff = await self._access(uow, case)
            return await uow.conversations.requested_changes(subject, staff=staff)

    async def post(
        self,
        submission_id: UUID,
        kind: EntryKind,
        text: str,
        *,
        signed_as_staff: bool = False,
        forum_message: ForumMessage | None = None,
    ) -> ConversationTimeline:
        """Write a message, or a note for staff only, and return the timeline after it.

        `forum_message` is the case forum message the entry was typed as, so it is not posted again.

        Raises:
            AuthorizationError: The caller may not write this kind of entry here.
            AwaitingStaffError: A participant already sent `UNANSWERED_LIMIT` messages in a row.
            ValidationError: The text is blank or too long.
        """
        if kind is EntryKind.EVENT:
            raise ValidationError
        body = message_body(text)
        if body is None:
            raise ValidationError(tr(t"conversation-empty = Write a message first."))
        async with self._uow_factory() as uow:
            subject, participant, staff = await self._access(uow, await uow.conversations.case(submission_id))
            from_staff = staff and not participant
            if (kind is EntryKind.NOTE and not staff) or (signed_as_staff and not from_staff):
                raise AuthorizationError
            if (
                not from_staff
                and kind is EntryKind.MESSAGE
                and await uow.conversations.unanswered(subject) >= UNANSWERED_LIMIT
            ):
                raise AwaitingStaffError
            await uow.conversations.append(
                subject,
                NewEntry(
                    kind=kind,
                    author_account_id=self._actor.require_account_id(),
                    from_staff=from_staff,
                    signed_as_staff=signed_as_staff,
                    body=body,
                ),
                forum_message=forum_message,
            )
            timeline = await uow.conversations.timeline(subject, staff=staff, as_staff=from_staff)
            await uow.commit()
        return timeline

    async def waiting_on_staff(self, selector: PageSelector, page_size: int) -> Page[WaitingCase]:
        """Cases whose next entry is staff's, longest waiting first, for those who may discuss them."""
        async with self._uow_factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_DISCUSS, uow=uow)
            return await uow.conversations.waiting_on_staff(selector, page_size)

    async def note_resubmission(self, build_id: int, revision: int) -> None:
        """Hand a build back to staff when its author edits it after staff asked for changes.

        Any edit to a pending build requests review again, so the conversation only moves when
        staff's latest event asked for changes to an earlier revision. By then the submission is
        already back in review. A repeated delivery finds the resubmission recorded and does nothing.
        """
        self._actor.require_worker()
        subject = Subject(build_id)
        async with self._uow_factory() as uow:
            if not await uow.conversations.awaits_resubmission(subject, revision):
                return
            await uow.conversations.append(
                subject, NewEntry(kind=EntryKind.EVENT, event=EventKind.RESUBMITTED, revision=revision)
            )
            await uow.commit()

    async def _access(self, uow: ConversationUnitOfWork, case: Case | None) -> tuple[Subject, bool, bool]:
        """The case's subject, whether the caller takes part, and whether they are staff.

        Raises:
            NotFoundError: There is no case, or the caller can neither take part nor discuss it.
        """
        account_id = self._actor.linked_account_id
        if case is None:
            raise NotFoundError
        staff = (await self._permissions.check(self._actor, BUILD_SUBMISSION_DISCUSS, uow=uow)).allowed
        participant = account_id is not None and account_id in case.participants
        if not (staff or participant):
            raise NotFoundError
        return case.subject, participant, staff


class CaseForum:
    """The Discord mirror of case conversations: one forum post each, one message per entry.

    The bot's sender works as a worker. Staff open a case's post from its review.
    """

    def __init__(
        self, uow_factory: UnitOfWorkFactory[ConversationUnitOfWork], permissions: PermissionService, *, actor: Actor
    ) -> None:
        self._uow_factory = uow_factory
        self._permissions = permissions
        self._actor = actor

    async def open(self, submission_id: UUID) -> tuple[Case, int, int | None]:
        """`submission_id`'s case, with its conversation ID and forum thread, for staff starting a discussion.

        Raises:
            NotFoundError: There is no such case, or the caller may not discuss it.
        """
        async with self._uow_factory() as uow:
            return await self._open(uow, await uow.conversations.case(submission_id))

    async def open_build(self, build_id: int) -> tuple[Case, int, int | None]:
        """`open` for the case of the submission that created `build_id`."""
        async with self._uow_factory() as uow:
            return await self._open(uow, await uow.conversations.build_case(build_id))

    async def _open(self, uow: ConversationUnitOfWork, case: Case | None) -> tuple[Case, int, int | None]:
        if case is None or not (await self._permissions.check(self._actor, BUILD_SUBMISSION_DISCUSS, uow=uow)).allowed:
            raise NotFoundError
        conversation_id, thread_id = await uow.case_forum.open(case.subject)
        await uow.commit()
        return case, conversation_id, thread_id

    async def submission_for_thread(self, thread_id: int) -> UUID | None:
        async with self._uow_factory() as uow:
            return await uow.case_forum.submission_for_thread(thread_id)

    async def rewrite_note(self, message_id: int, text: str) -> None:
        """Follow an edit to a note the caller typed in the forum. Other messages are left alone.

        Raises:
            AuthorizationError: The caller may no longer discuss cases.
            ValidationError: The text is blank or too long.
        """
        body = message_body(text)
        if body is None:
            raise ValidationError(tr(t"conversation-empty = Write a message first."))
        async with self._uow_factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_DISCUSS, uow=uow)
            await uow.case_forum.rewrite_note(message_id, self._actor.require_account_id(), body)
            await uow.commit()

    async def delete_notes(self, message_ids: Sequence[int]) -> None:
        """Follow forum messages being deleted: a note goes with its message. Other entries stay."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            await uow.case_forum.delete_notes(message_ids)
            await uow.commit()

    async def pending(self, *, since: Instant, limit: int) -> tuple[ForumItem, ...]:
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            return await uow.case_forum.pending(since=since, limit=limit)

    async def attach(self, conversation_id: int, thread_id: int) -> int:
        """Record a newly opened post; the thread to use, which is another's if two raced."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            recorded = await uow.case_forum.attach(conversation_id, thread_id)
            await uow.commit()
            return recorded

    async def detach(self, thread_id: int) -> None:
        """Forget a deleted post, so its conversation can get another. Entries posted there stay posted."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            await uow.case_forum.detach(thread_id)
            await uow.commit()

    async def claim(self, entry_id: int, thread_id: int) -> bool:
        """Record an entry as about to be sent; False when another sender has it."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            claimed = await uow.case_forum.claim(entry_id, thread_id)
            await uow.commit()
            return claimed

    async def delivered(self, entry_id: int, message_id: int) -> None:
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            await uow.case_forum.delivered(entry_id, message_id)
            await uow.commit()

    async def retry_unsent(self, *, older_than: Instant, limit: int) -> int:
        """Offer claims Discord never confirmed to `pending` again; how many were released."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            stale = await uow.case_forum.unsent(older_than=older_than, limit=limit)
            await uow.case_forum.release(stale)
            await uow.commit()
            return len(stale)

    async def staff(self) -> tuple[int, frozenset[int]]:
        """The permission epoch, and the Discord IDs of linked accounts that may discuss cases
        everywhere as of it. The epoch moves whenever a permission changes."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            epoch = await uow.permissions.epoch()
            candidates = await uow.case_forum.staff_candidates()
            staff = set()
            for account_id, discord_id in candidates.items():
                actor = UserActor(account_id=account_id, discord_user_id=discord_id)
                if (await self._permissions.check(actor, BUILD_SUBMISSION_DISCUSS, uow=uow)).allowed:
                    staff.add(discord_id)
            return epoch, frozenset(staff)

    async def role_holders(self, role_id: int) -> frozenset[int]:
        """The Discord IDs the bot gave the case staff role and has not taken it from."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            return await uow.case_forum.role_holders(role_id)

    async def set_role_holder(self, role_id: int, discord_user_id: int, *, holds: bool) -> None:
        """Record giving the role before doing so, and taking it only once it is gone."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            await uow.case_forum.set_role_holder(role_id, discord_user_id, holds=holds)
            await uow.commit()
