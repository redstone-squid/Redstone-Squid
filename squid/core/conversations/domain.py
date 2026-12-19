"""Who is waiting on whom in a conversation, and what each entry does to that."""

from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar
from uuid import UUID

from whenever import Instant

from squid.core.builds.history import HistoryActor
from squid.core.conversations.reasons import ReasonChoice


@dataclass(frozen=True, slots=True)
class Subject:
    """What a conversation is about: a build's own review, or one proposed edit to it.

    A build's own review covers its submission, any requested changes and a later take-down.
    """

    build_id: int
    edit_submission_id: UUID | None = None


class EntryKind(StrEnum):
    MESSAGE = "message"
    """Read by everyone in the conversation."""
    NOTE = "note"
    """Read by staff only."""
    EVENT = "event"
    """A decision or a step in the review, read by everyone."""


class EventKind(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"
    CHANGES_REQUESTED = "changes_requested"
    RESUBMITTED = "resubmitted"
    """The author edited the build after staff asked for changes."""
    REOPENED = "reopened"
    """Staff undid a decision, so the build is reviewed again."""


class Awaiting(StrEnum):
    STAFF = "staff"
    AUTHOR = "author"


MESSAGE_LIMIT = 2000
"""Characters in a message, as many as one Discord message holds."""
UNANSWERED_LIMIT = 5
"""Messages a participant may send in a row; any staff entry resets the count."""


@dataclass(frozen=True, slots=True, kw_only=True)
class NewEntry:
    kind: EntryKind
    author_account_id: int | None = None
    """None when Squid writes the entry itself."""
    from_staff: bool = False
    signed_as_staff: bool = False
    event: EventKind | None = None
    body: str | None = None
    reasons: tuple[ReasonChoice, ...] = ()
    revision: int | None = None

    def awaiting_after(self, current: Awaiting | None, *, settled: bool) -> Awaiting | None:
        """Who must write next once this entry is added.

        `settled` says the submission is decided or withdrawn, so a staff message expects no answer.
        """
        match self.kind, self.event:
            case EntryKind.NOTE, _:
                return current
            case EntryKind.MESSAGE, _:
                if not self.from_staff:
                    return Awaiting.STAFF
                return None if settled else Awaiting.AUTHOR
            case _, EventKind.APPROVED | EventKind.REJECTED:
                return None
            case _, EventKind.CHANGES_REQUESTED:
                return Awaiting.AUTHOR
            case _:
                return Awaiting.STAFF


@dataclass(frozen=True, slots=True)
class Case:
    """The submission a conversation is about, and who takes part.

    Participants are the build's maintainers and whoever submitted this version.
    """

    subject: Subject
    submission_id: UUID
    build_id: int
    participants: frozenset[int]


@dataclass(frozen=True, slots=True)
class ForumMessage:
    """A Discord message in a case forum post."""

    thread_id: int
    message_id: int


@dataclass(frozen=True, slots=True)
class ConversationEntryAdded:
    """Published with every entry, so workers can deliver it after commit."""

    event_type: ClassVar[str] = "conversation.entry_added"
    aggregate_kind: ClassVar[str] = "conversation"
    schema_version: ClassVar[int] = 1

    aggregate_id: int
    entry_id: int

    def payload(self) -> dict[str, object]:
        return {"entry_id": self.entry_id}


@dataclass(frozen=True, slots=True, kw_only=True)
class TimelineEntry:
    id: int
    kind: EntryKind
    created_at: Instant
    author: HistoryActor | None
    """Who wrote it; None for Squid itself, or for staff signing as Staff when a participant reads it."""
    from_staff: bool
    signed_as_staff: bool
    event: EventKind | None
    body: str | None
    reasons: tuple[ReasonChoice, ...]
    revision: int | None


@dataclass(frozen=True, slots=True)
class ConversationTimeline:
    awaiting: Awaiting | None
    """Who must write next; None once the case is settled and nobody has written since."""
    entries: tuple[TimelineEntry, ...]
    notes: bool = False
    """Whether the viewer reads and writes staff notes."""
    as_staff: bool = False
    """Whether the viewer writes as staff, and so may sign as Staff. A participant never does."""


@dataclass(frozen=True, slots=True)
class ForumItem:
    """An entry still to be posted in the case forum, as staff see it."""

    case: Case
    conversation_id: int
    thread_id: int | None
    """None until the bot opens the conversation's post."""
    awaiting: Awaiting | None
    entry: TimelineEntry


@dataclass(frozen=True, slots=True)
class WaitingCase:
    """A case waiting on staff, and since when: its last message or event."""

    submission_id: UUID
    build_id: int
    edit: bool
    since: Instant
