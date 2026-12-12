"""Account-facing views of submitted builds and proposed edits."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol
from uuid import UUID

from pydantic import JsonValue

from squid.core.builds.domain.models import PublicBuildStatus
from squid.core.catalogue.domain.titles import CatalogueName


class SubmissionStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    STALE = "stale"


@dataclass(frozen=True)
class SubmissionSummary:
    id: UUID
    build_id: int
    title: str | None
    kind: Literal["new_build", "edit"]
    status: SubmissionStatus
    submitted_at: datetime
    published: bool
    decided_revision: int | None


@dataclass(frozen=True)
class SubmissionChange:
    """One field a proposed edit changes, with its JSON value before and after."""

    field: str
    before: JsonValue
    after: JsonValue


@dataclass(frozen=True)
class SubmissionDetail:
    submission: SubmissionSummary
    base_revision: int | None
    vote_session_id: int | None
    facts: dict[str, JsonValue]
    review_revision: int | None
    reviewed_facts: dict[str, JsonValue]
    feedback: str | None = None
    can_approve: bool = False
    can_reject: bool = False
    comment: str | None = None
    changes: tuple[SubmissionChange, ...] = ()
    """What an edit would change, in the vote's field names. Empty for a new build."""


@dataclass(frozen=True)
class PortfolioBuild:
    """A published build an account submitted or is credited on, with its credit roles."""

    build_id: int
    catalogue_name: CatalogueName
    given_name: str | None
    roles: tuple[str, ...]
    status: PublicBuildStatus = PublicBuildStatus.UNKNOWN
    details_need_verification: bool = False


@dataclass(frozen=True, slots=True)
class SubmissionListFilters:
    statuses: tuple[SubmissionStatus, ...] = ()


ALL_SUBMISSIONS = SubmissionListFilters()


class ReviewFeedbackWriter(Protocol):
    async def set_feedback(self, build_id: int, feedback: str | None, *, edit_vote_id: int | None = None) -> None:
        """Store the reviewer's feedback on a new build's submission, or on the edit reviewed by `edit_vote_id`."""
        ...


class SubmissionReviewRepository(ReviewFeedbackWriter, Protocol):
    async def target(self, submission_id: UUID, account_id: int) -> tuple[int, int | None] | None: ...

    async def cancel_pending(self, submission_id: UUID, account_id: int) -> None: ...
