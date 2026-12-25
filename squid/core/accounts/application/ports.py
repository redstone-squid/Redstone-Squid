"""Account application ports, keyed by account rather than by identity provider."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from whenever import Instant

from squid.core.accounts.domain import (
    AccountMerge,
    ClaimStatus,
    CreatorProfile,
    CreatorProfileRecord,
    CreditedAlias,
    CreditedNameOwnership,
    CreditRetention,
    IdentityProvider,
    IdentityRefresh,
    LinkReservation,
    PrivacyNoticeReceipt,
    ProfileUpdate,
)
from squid.core.accounts.models import (
    Account,
    AccountIdentity,
    AccountProfile,
    AliasClaim,
    CataloguePreference,
    CreatorAlias,
    MergeTicket,
)
from squid.core.builds.application.ports import BuildEditingUnitOfWork
from squid.core.builds.history import HistoryActor
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.application.ports import PermissionUnitOfWork


@dataclass(frozen=True, slots=True)
class ReviewedCredit:
    """A claimed credit as staff decide it: its build's names and the credit's current owner.

    The build is null when it no longer exists, and `owner` when nobody owns the credit.
    """

    credit_id: UUID
    build_id: int
    catalogue_name: CatalogueName | None
    given_name: str | None
    owner: HistoryActor | None


@dataclass(frozen=True, slots=True)
class ClaimReview:
    """A pending claim with what staff need to decide it, in the claim's credit order.

    `claim.claimant` is loaded with its identities.
    """

    claim: AliasClaim
    claimant: HistoryActor
    credits: tuple[ReviewedCredit, ...]


@dataclass(frozen=True, slots=True)
class VerificationLinkResult:
    """Outcome of attempting to consume a verification code and link its Java identity.

    An empty result means no valid code was found. `reservation_expired` identifies
    a rejected hold; `conflicting_java_uuid` identifies an existing Java link that
    prevented redemption. Only a successful link supplies `refresh`.
    """

    account: Account | None = None
    conflicting_java_uuid: UUID | None = None
    reservation_expired: bool = False
    """The code was valid but the hold committing it had lapsed or been taken over.

    Kept apart from an empty result so the caller can say the prompt expired rather than claim a
    correct code was invalid.
    """

    refresh: IdentityRefresh | None = None
    """The linked name, and the one it replaced, after consuming the code."""


class AccountMinecraftAuthorization(Protocol):
    """Account existence and verified Java ownership."""

    async def account_exists(self, account_id: int) -> bool:
        """Return whether the account exists."""
        ...

    async def verified_java_identity(self, *, account_id: int, java_uuid: UUID) -> AccountIdentity | None:
        """Return the account's verified identity for this Java UUID, or None if it does not own one."""
        ...


class AccountRepository(Protocol):
    """Persistence operations required by :class:`AccountService`."""

    async def create(
        self,
        *,
        consent: PrivacyNoticeReceipt | None = None,
        identities: Sequence[AccountIdentity] = (),
    ) -> Account: ...

    async def lock_for_edit(self, account_id: int) -> Account: ...

    async def get(self, account_id: int) -> Account | None: ...

    async def map_by_id(self, account_ids: Sequence[int]) -> dict[int, Account]: ...

    async def account_ids_for_discord_users(self, user_ids: Collection[int]) -> dict[int, int]: ...

    async def account_id_for_identity(self, provider: IdentityProvider, subject: str) -> int | None: ...
    async def get_by_identity(self, provider: IdentityProvider, subject: str) -> Account | None: ...

    async def get_or_create_identity(
        self, provider: IdentityProvider, subject: str, *, consent: PrivacyNoticeReceipt | None = None
    ) -> Account: ...

    async def update_consent(self, account_id: int, consent: PrivacyNoticeReceipt) -> Account: ...

    async def unlink_identity(self, account_id: int, identity_id: int) -> AccountIdentity | None:
        """Atomically remove an owned identity, raising LastIdentityError if it is the last.

        Return None for a missing identity or one owned by another account.
        """
        ...

    async def set_identity_visibility(
        self, account_id: int, identity_id: int, *, is_public: bool
    ) -> AccountIdentity: ...

    async def record_username(self, provider: IdentityProvider, subject: str, username: str) -> None: ...

    async def discord_ids_without_username(self) -> Sequence[int]: ...

    async def set_identity_avatar_key(self, account_id: int, identity_id: int, avatar_key: str | None) -> None: ...

    async def catalogue_preferences(self, account_id: int) -> Sequence[CataloguePreference]: ...

    async def save_catalogue_preference(self, preference: CataloguePreference) -> None: ...

    async def get_profile(self, account_id: int) -> AccountProfile | None: ...

    async def upsert_profile(self, account_id: int, update_request: ProfileUpdate) -> AccountProfile: ...

    async def clear_profile(self, account_id: int) -> AccountProfile: ...

    async def replace_merge_ticket(self, account_id: int, code: str, ttl_seconds: int) -> MergeTicket: ...

    async def offer_merge(
        self, *, surviving_account_id: int, absorbed_account_id: int, ttl_seconds: int
    ) -> MergeTicket: ...

    async def peek_merge_ticket(self, code: str) -> MergeTicket | None: ...

    async def consume_merge_ticket(self, code: str) -> MergeTicket | None: ...

    async def peek_merge_offer(self, *, surviving_account_id: int, absorbed_account_id: int) -> MergeTicket | None: ...

    async def consume_merge_offer(
        self, *, surviving_account_id: int, absorbed_account_id: int
    ) -> MergeTicket | None: ...

    async def merge(self, *, surviving_account_id: int, absorbed_account_id: int) -> AccountMerge: ...

    async def delete(self, account_id: int, credits: CreditRetention) -> None: ...

    async def get_alias(self, alias_id: int) -> CreatorAlias | None: ...

    async def get_alias_by_name(self, name: str) -> CreatorAlias | None: ...

    async def credit_ownership(self, alias_id: int, *, viewer_account_id: int | None) -> CreditedNameOwnership: ...

    async def account_id_for_public_id(self, public_id: UUID) -> int | None: ...

    async def account_ids_for_public_ids(self, public_ids: Collection[UUID]) -> dict[UUID, int]:
        """Resolve active accounts, including merged public IDs and excluding deleted accounts."""
        ...

    async def public_ids_for(self, account_ids: Collection[int]) -> dict[int, UUID]:
        """Return the public ID of each existing account; merged-away accounts are omitted."""
        ...

    async def staff_names_for(self, account_ids: Collection[int]) -> dict[int, str]:
        """Name accounts for staff, hidden profiles and private identities included."""
        ...

    async def get_creator_profile(self, public_id: UUID) -> CreatorProfile | None: ...

    async def get_creator_profile_record(self, public_id: UUID) -> CreatorProfileRecord | None: ...

    async def credited_aliases(self, account_id: int) -> tuple[CreditedAlias, ...]:
        """Name every alias published builds credit to the account, with build counts, by name."""
        ...

    async def credit_owners(self, build_id: int) -> dict[int, UUID]: ...

    async def request_claim(self, *, name: str, account_id: int) -> AliasClaim: ...

    async def claim_page(
        self,
        *,
        account_id: int | None,
        selector: PageSelector,
        page_size: int,
        history: bool = False,
        claim_id: int | None = None,
    ) -> Page[AliasClaim]: ...

    async def review_claims(self, claims: Sequence[AliasClaim]) -> tuple[ClaimReview, ...]:
        """Describe claims loaded with their claimants for staff, in a fixed number of queries."""
        ...

    async def pending_claims(self, *, with_claimants: bool = False) -> Sequence[AliasClaim]: ...

    async def resolve_claim(
        self,
        *,
        claim_id: int,
        status: ClaimStatus,
        resolved_by_account_id: int,
        reassign: bool = False,
        credit_ids: Collection[UUID] | None = None,
    ) -> AliasClaim: ...

    async def consume_code_and_link_account(
        self,
        *,
        account_id: int,
        code: str,
        consent: PrivacyNoticeReceipt,
        reservation_token: str | None = None,
    ) -> VerificationLinkResult: ...

    async def reserve_verification_code(self, code: str, *, ttl_seconds: int) -> LinkReservation | None: ...

    async def release_verification_code(self, code: str, reservation_token: str) -> bool: ...

    async def refresh_java_identity(self, *, account_id: int, java_uuid: UUID, username: str) -> IdentityRefresh: ...

    async def replace_verification_code(self, *, minecraft_uuid: UUID, code: str, username: str) -> bool:
        """Replace the UUID's codes; return False if another UUID holds a valid copy of `code`."""
        ...

    async def verification_lockout(self, provider: IdentityProvider, subject: str) -> Instant | None: ...

    async def record_verification_failure(
        self, provider: IdentityProvider, subject: str, *, max_failures: int, lockout_seconds: int
    ) -> Instant | None: ...

    async def clear_verification_failures(self, provider: IdentityProvider, subject: str) -> None: ...


class AccountUnitOfWork(BuildEditingUnitOfWork, PermissionUnitOfWork, Protocol):
    @property
    def accounts(self) -> AccountRepository: ...
