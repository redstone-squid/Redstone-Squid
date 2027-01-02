"""Public people, and the suggestions that change them."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from squid.core.builds.history import HistoryActor
from squid.core.creators.application.ports import CreatorRef, ReviewedCredit, ReviewedHandle, SuggestionReview
from squid.core.creators.domain.handles import Handle
from squid.core.creators.domain.platforms import Platform
from squid.core.creators.domain.profiles import PublicHandle
from squid.core.creators.domain.suggestions import CreatorChange, SuggestionDecision, SuggestionStatus
from squid.core.creators.models import CreatorHandle, CreditedNameEntry


class CreditedNameDetail(BaseModel):
    """A name that builds credit, which several people can share."""

    model_config = ConfigDict(extra="forbid")

    id: int
    name: str

    @classmethod
    def from_domain(cls, name: CreditedNameEntry) -> CreditedNameDetail:
        assert name.id is not None
        return cls(id=name.id, name=name.name)


class HandleInput(BaseModel):
    """Another place to find someone, as typed or pasted."""

    text: str = Field(min_length=1, max_length=2048)
    """A web address, username or platform ID."""
    platform: Platform | None = None
    """Needed unless `text` is a web address or Minecraft UUID, which say so themselves."""


class OtherHandle(BaseModel):
    """Where else to find someone, as people told us rather than an identity they linked."""

    id: int
    platform: Platform
    value: str
    url: str | None
    is_public: bool

    @classmethod
    def from_row(cls, row: CreatorHandle) -> OtherHandle:
        return cls(id=row.id, platform=row.platform, value=row.value, url=row.handle.url, is_public=row.is_public)


class DecisionInput(BaseModel):
    """Which parts of a suggestion to approve. Whatever it leaves out is rejected."""

    handles: dict[int, Literal["public", "staff"]] = Field(default_factory=dict)
    """The handles to keep, by position, and whether everyone or only staff may see each."""
    credit_ids: list[UUID] = Field(default_factory=list)
    reassign: bool = False
    """Whether to take credits that belong to someone else, which 409 `CREDIT_OWNED` asks about."""

    def to_domain(self) -> SuggestionDecision:
        return SuggestionDecision(self.handles, tuple(self.credit_ids), self.reassign)


class SuggestionInput(BaseModel):
    """A change to a creator nobody has claimed, or a new creator.

    A claimed page accepts only credits and a merge, which its owner answers.
    """

    model_config = ConfigDict(extra="forbid")

    creator_id: UUID | None = None
    """The creator to change. Null proposes a new one, which needs `display_name`."""
    display_name: str | None = None
    handles: list[HandleInput] = Field(default_factory=list)
    removed_handle_ids: list[int] = Field(default_factory=list)
    credit_ids: list[UUID] = Field(default_factory=list)
    merge_creator_id: UUID | None = None
    """Another page about the same person. Nothing else may come with a merge."""
    source: str = ""
    """How the suggester knows. Needed for handles and merges."""
    decision: DecisionInput | None = None
    """Staff only: settle the suggestion as it is filed."""

    def to_domain(self) -> CreatorChange:
        return CreatorChange(
            self.display_name,
            tuple(Handle.parse(handle.text, handle.platform) for handle in self.handles),
            tuple(self.removed_handle_ids),
            tuple(self.credit_ids),
            self.merge_creator_id,
            self.source,
        )


class CreatorSuggestionDetail(BaseModel):
    """A suggestion, without anything the reader may not see.

    Only staff see who else has each handle, who owns each credit, `evidence`, and names of proposed
    or hidden creators.
    """

    id: int
    status: SuggestionStatus
    created_at: datetime
    resolved_at: datetime | None
    undone_at: datetime | None
    """When staff undid an approved merge."""
    subject: str | None
    """Who it is about."""
    creator: CreatorRef | None
    """Null for a new person the reader may not see yet."""
    merge: CreatorRef | None
    """Another page about the same person, to lead to `creator`."""
    display_name: str | None
    """The suggested name."""
    handles: list[ReviewedHandle]
    removed_handles: list[PublicHandle]
    credits: list[ReviewedCredit]
    approved_credit_ids: list[UUID]
    source: str
    build_id: int | None
    """The build whose submission came with this suggestion."""
    suggested_by: HistoryActor | None
    resolved_by: HistoryActor | None
    evidence: list[PublicHandle]
    """The suggester's linked identities, private ones too, when they say the page is theirs."""
    from_link: bool
    """The owner linked an ID the other page had, so their answer settles this without staff."""
    decide_after: datetime | None
    """When staff may decide although the page's owner has not answered. Null when no answer is needed."""

    @classmethod
    def from_review(cls, review: SuggestionReview) -> CreatorSuggestionDetail:
        row = review.suggestion
        return cls(
            id=row.id,
            status=row.status,
            created_at=row.created_at.to_stdlib(),
            resolved_at=None if row.resolved_at is None else row.resolved_at.to_stdlib(),
            undone_at=None if row.undone_at is None else row.undone_at.to_stdlib(),
            subject=review.subject,
            creator=review.creator,
            merge=review.merge,
            display_name=row.display_name,
            handles=list(review.handles),
            removed_handles=list(review.removed),
            credits=list(review.credits),
            approved_credit_ids=[UUID(key) for key in row.approved_credit_ids],
            source=review.source,
            build_id=row.build_id,
            suggested_by=review.suggested_by,
            resolved_by=review.resolved_by,
            evidence=list(review.evidence),
            from_link=row.from_link,
            decide_after=None if review.decide_after is None else review.decide_after.to_stdlib(),
        )


class MergeAnswer(BaseModel):
    same_person: bool


class HandleVisibility(BaseModel):
    public: bool


class CreatorVisibility(BaseModel):
    hidden: bool
