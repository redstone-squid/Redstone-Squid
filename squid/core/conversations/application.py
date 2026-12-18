"""Read a submission's conversation and write to it, as a participant or as staff."""

from dataclasses import replace
from typing import Protocol
from uuid import UUID

from squid.core.actors import Actor
from squid.core.conversations.domain import (
    MESSAGE_LIMIT,
    UNANSWERED_LIMIT,
    Case,
    ConversationTimeline,
    EntryKind,
    EventKind,
    NewEntry,
    Subject,
)
from squid.core.conversations.errors import AwaitingStaffError
from squid.core.errors import AuthorizationError, NotFoundError, ValidationError
from squid.core.i18n import tr
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_DISCUSS
from squid.core.unit_of_work import UnitOfWorkFactory


class ConversationRepository(Protocol):
    async def append(self, subject: Subject, entry: NewEntry) -> None: ...

    async def timeline(self, subject: Subject, *, staff: bool) -> ConversationTimeline: ...

    async def changes_requested(self, subject: Subject) -> bool: ...

    async def unanswered(self, subject: Subject) -> int: ...

    async def case(self, submission_id: UUID) -> Case | None: ...


class ConversationUnitOfWork(PermissionUnitOfWork, Protocol):
    @property
    def conversations(self) -> ConversationRepository: ...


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
            subject, participant, staff = await self._access(uow, submission_id)
            timeline = await uow.conversations.timeline(subject, staff=staff)
        return replace(timeline, notes=staff, as_staff=staff and not participant)

    async def post(
        self, submission_id: UUID, kind: EntryKind, text: str, *, signed_as_staff: bool = False
    ) -> ConversationTimeline:
        """Write a message, or a note for staff only, and return the timeline after it.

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
            subject, participant, staff = await self._access(uow, submission_id)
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
            )
            timeline = await uow.conversations.timeline(subject, staff=staff)
            await uow.commit()
        return replace(timeline, notes=staff, as_staff=from_staff)

    async def note_resubmission(self, build_id: int, revision: int) -> None:
        """Hand a build back to staff when its author edits it after staff asked for changes.

        Any edit to a pending build requests review again, so the conversation only moves while
        changes are requested. A repeated delivery finds them already resubmitted and does nothing.
        """
        self._actor.require_worker()
        subject = Subject.build(build_id)
        async with self._uow_factory() as uow:
            if not await uow.conversations.changes_requested(subject):
                return
            await uow.conversations.append(
                subject, NewEntry(kind=EntryKind.EVENT, event=EventKind.RESUBMITTED, revision=revision)
            )
            await uow.commit()

    async def _access(self, uow: ConversationUnitOfWork, submission_id: UUID) -> tuple[Subject, bool, bool]:
        """The submission's subject, whether the caller takes part, and whether they are staff.

        Raises:
            NotFoundError: The submission does not exist, or the caller can neither take part nor discuss it.
        """
        case = await uow.conversations.case(submission_id)
        account_id = self._actor.linked_account_id
        if case is None:
            raise NotFoundError
        staff = (await self._permissions.check(self._actor, BUILD_SUBMISSION_DISCUSS, uow=uow)).allowed
        participant = account_id is not None and account_id in case.participants
        if not (staff or participant):
            raise NotFoundError
        return case.subject, participant, staff
