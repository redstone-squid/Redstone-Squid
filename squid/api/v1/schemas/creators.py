"""Public creator representations."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from squid.core.accounts.application.ports import ClaimReview, ReviewedCredit
from squid.core.accounts.domain import ClaimStatus, IdentityProvider
from squid.core.accounts.models import AccountIdentity, AliasClaim
from squid.core.builds.history import HistoryActor
from squid.core.creators.models import CreditedNameEntry


class CreditedNameDetail(BaseModel):
    """A name that builds credit, which several people can share."""

    model_config = ConfigDict(extra="forbid")

    id: int
    name: str

    @classmethod
    def from_domain(cls, alias: CreditedNameEntry) -> CreditedNameDetail:
        assert alias.id is not None
        return cls(id=alias.id, name=alias.name)


class CreditClaimApproval(BaseModel):
    credit_ids: list[UUID] = Field(min_length=1)
    reassign: bool = False


class ClaimSelection(BaseModel):
    credit_id: UUID
    build_id: int


class CreditClaimDetail(BaseModel):
    id: int
    name: str
    created_at: datetime
    resolved_at: datetime | None
    status: ClaimStatus
    credits: list[ClaimSelection]
    approved_credit_ids: list[UUID]
    claimant_id: UUID | None = None

    @classmethod
    def from_claim(cls, claim: AliasClaim) -> CreditClaimDetail:
        return cls(
            id=claim.id,
            name=claim.alias_name,
            claimant_id=claim.claimant.public_account_id if claim.claimant else None,
            created_at=claim.created_at.to_stdlib(),
            resolved_at=claim.resolved_at.to_stdlib() if claim.resolved_at else None,
            status=claim.status,
            credits=[
                ClaimSelection(credit_id=UUID(key), build_id=item["build_id"])
                for key, item in claim.selected_credits.items()
            ],
            approved_credit_ids=[UUID(key) for key in claim.approved_credit_ids],
        )


class ClaimantIdentity(BaseModel):
    """A linked identity staff can check the claimed name against, public or not."""

    provider: IdentityProvider
    subject: str
    display_name: str | None
    verified_at: datetime | None

    @classmethod
    def from_domain(cls, identity: AccountIdentity) -> ClaimantIdentity:
        verified = identity.verified_at
        return cls(
            provider=identity.provider,
            subject=identity.subject,
            display_name=identity.display_name,
            verified_at=None if verified is None else verified.to_stdlib(),
        )


class CreditClaimReview(BaseModel):
    """A pending claim with what staff need to decide it on one screen.

    Each credit names its build and current owner, which approval replaces only with
    `reassign`. The claimant's identities include private ones, as evidence.
    """

    id: int
    name: str
    created_at: datetime
    claimant: HistoryActor
    claimant_identities: list[ClaimantIdentity]
    credits: list[ReviewedCredit]

    @classmethod
    def from_review(cls, review: ClaimReview) -> CreditClaimReview:
        claim = review.claim
        identities = () if claim.claimant is None else claim.claimant.identities
        return cls(
            id=claim.id,
            name=claim.alias_name,
            created_at=claim.created_at.to_stdlib(),
            claimant=review.claimant,
            claimant_identities=[ClaimantIdentity.from_domain(identity) for identity in identities],
            credits=list(review.credits),
        )
