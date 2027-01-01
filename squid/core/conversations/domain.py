"""Who is waiting on whom in a conversation, and what each entry does to that."""

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import ClassVar
from uuid import UUID

from whenever import Instant

from squid.core.builds.history import HistoryActor
from squid.core.conversations.reasons import ReasonChoice
from squid.core.submissions.application.reviews import SubmissionChange
from squid.core.voting.domain import VoteChoice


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
    """The author edited the submission after staff asked for changes."""
    EDITED = "edited"
    """Someone edited a build under review without answering a request for changes."""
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
    field: str | None = None

    def awaiting_after(self, current: Awaiting | None, *, settled: bool) -> Awaiting | None:
        """Who must write next once this entry is added.

        `settled` says the submission is decided or withdrawn, so a staff message expects no answer.
        """
        match self.kind, self.event:
            case (EntryKind.NOTE, _) | (_, EventKind.EDITED):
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
    field: str | None = None
    """The edit-form field a message or note is about."""
    version: int = 1
    """The submission's version when this was written, or the version this edit made."""
    changes: tuple[SubmissionChange, ...] = ()
    """What an edit changed. Consecutive edits by one person are one entry."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewVersion:
    """A submission as it stood for review after one person's edits. The first is what was submitted."""

    number: int
    created_at: Instant
    author: HistoryActor | None
    """None for a voter, who is not told who submitted a build."""
    since: tuple[SubmissionChange, ...]
    """What later versions changed, from this one to the latest."""


@dataclass(frozen=True, slots=True)
class OutdatedVote:
    """The viewer's vote on an earlier version, which a later edit closed without counting."""

    version: int
    choice: VoteChoice


@dataclass(frozen=True, slots=True)
class ConversationTimeline:
    awaiting: Awaiting | None
    """Who must write next; None once the case is settled and nobody has written since."""
    entries: tuple[TimelineEntry, ...]
    notes: bool
    """Whether the viewer reads and writes staff notes."""
    as_staff: bool
    """Whether the viewer writes as staff, and so may sign as Staff. A participant never does."""
    versions: tuple[ReviewVersion, ...] = ()
    """Oldest first; empty for an imported build, which was never submitted."""
    can_write: bool = True
    """False for a voter, who reads only the edits and decisions."""
    outdated_vote: OutdatedVote | None = None

    def for_voter(self) -> ConversationTimeline:
        """Only edits and decisions, without messages, the submitter's name or earlier wording.

        Text someone replaced may have been removed for a reason, so a voter sees only that it changed.
        """
        return replace(
            self,
            awaiting=None,
            entries=tuple(
                replace(
                    entry,
                    author=entry.author if entry.from_staff else None,
                    body=None,
                    changes=SubmissionChange.without_wording(entry.changes),
                )
                for entry in self.entries
                if entry.kind is EntryKind.EVENT
            ),
            notes=False,
            as_staff=False,
            versions=tuple(
                replace(version, author=None, since=SubmissionChange.without_wording(version.since))
                for version in self.versions
            ),
            can_write=False,
        )


@dataclass(frozen=True, slots=True)
class ForumItem:
    """An entry still to be posted in the case forum, as staff see it."""

    case: Case
    conversation_id: int
    thread_id: int | None
    """None until the bot opens the conversation's post."""
    awaiting: Awaiting | None
    entry: TimelineEntry
