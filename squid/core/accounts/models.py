"""Store accounts, the external identities that sign in to them, and claims on credits.

VerificationCode rows support Java identity linking. MergeTicket rows authorize
combining existing accounts.
"""

import uuid
from typing import TypedDict

from sqlalchemy import (
    UUID,
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column
from whenever import Instant

from squid.core.accounts.domain import MERGE_TICKET_TTL_SECONDS, ClaimStatus, IdentityProvider
from squid.core.accounts.domain.models import _POSITIVE_DECIMAL, _identity_order
from squid.core.accounts.domain.privacy import PrivacyNoticeReceipt
from squid.core.edits.revisions import Revisioned
from squid.core.errors import ValidationError
from squid.core.persistence.base import Base
from squid.core.persistence.mixins import CreatedAtMixin
from squid.core.persistence.types import InstantUTC, StrEnumText
from squid.core.snowflake import DELETED_DISCORD_USER_ID
from squid_i18n import md_tr

_PROVIDER_VALUES = ", ".join(f"'{provider.value}'" for provider in IdentityProvider)
"""Generated from the enum so the CHECK cannot drift from the domain."""


class CataloguePreference(Base, kw_only=True):
    """Saved catalogue filters and sort order for an account and tab."""

    __tablename__ = "catalogue_preferences"
    __table_args__ = (CheckConstraint("scope IN ('builds', 'records')", name="catalogue_preferences_scope_check"),)

    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    scope: Mapped[str] = mapped_column(Text, primary_key=True)
    filters: Mapped[str] = mapped_column(Text)
    sort: Mapped[str] = mapped_column(Text)


class Account(CreatedAtMixin, Revisioned, Base, kw_only=True):
    """An internal caller independent of every external identity provider."""

    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("public_account_id", name="accounts_public_account_id_key"),
        UniqueConstraint("id", "public_account_id", name="accounts_id_public_account_id_key"),
        CheckConstraint("revision > 0", name="accounts_revision_positive"),
        CheckConstraint(
            "(privacy_notice_version IS NULL) = (privacy_notice_acknowledged_at IS NULL)",
            name="accounts_privacy_notice_receipt_complete",
        ),
        CheckConstraint(
            "deleted_at IS NULL OR privacy_notice_version IS NULL", name="accounts_tombstone_has_no_receipt"
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True, default=None)
    """Internal account identifier; assigned when the account is first saved."""
    public_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()"), default_factory=uuid.uuid4
    )
    title_baseline: Mapped[tuple[int, ...] | None] = mapped_column(ARRAY(BigInteger, as_tuple=True), default=None)
    time_zone: Mapped[str | None] = mapped_column(Text, default=None)
    """IANA name of the zone the person's typed times are read in."""
    discord_build_indexing_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    privacy_notice_version: Mapped[str | None] = mapped_column(Text, default=None)
    privacy_notice_acknowledged_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    deleted_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    """When the owner deleted the account; the row stays as an empty tombstone for retained references."""

    identities: tuple[AccountIdentity, ...] = ()
    """Linked identities, populated together by the repository."""

    consent: PrivacyNoticeReceipt | None = None

    def identities_for(self, provider: IdentityProvider) -> tuple[AccountIdentity, ...]:
        """Return every identity for *provider* in persistence order."""
        return tuple(identity for identity in self.identities if identity.provider is provider)

    def identity_for(self, provider: IdentityProvider, subject: str) -> AccountIdentity | None:
        """Return the identity for one exact canonical provider subject, if present."""
        return next((identity for identity in self.identities_for(provider) if identity.subject == subject), None)

    def can_unlink(self, identity_id: int) -> bool:
        """Whether removing one identity still leaves the account a way to sign in.

        An account always keeps at least one identity, even when none of them can sign in.
        """
        remaining = [identity for identity in self.identities if identity.id != identity_id]
        if len(remaining) == len(self.identities) or not remaining:
            return False
        removed = next(identity for identity in self.identities if identity.id == identity_id)
        return not removed.provider.signs_in or any(identity.provider.signs_in for identity in remaining)

    def most_recent_identity_for(self, provider: IdentityProvider) -> AccountIdentity | None:
        """Return the most recently verified identity for *provider*, breaking ties by persistence order."""
        selected: AccountIdentity | None = None
        for identity in self.identities_for(provider):
            if selected is None:
                selected = identity
                continue
            if selected.verified_at is None:
                if identity.verified_at is not None or _identity_order(identity) > _identity_order(selected):
                    selected = identity
                continue
            if identity.verified_at is not None and (
                identity.verified_at > selected.verified_at
                or (
                    identity.verified_at == selected.verified_at
                    and _identity_order(identity) > _identity_order(selected)
                )
            ):
                selected = identity
        return selected


class AccountIdentity(CreatedAtMixin, Base, kw_only=True):
    """A verified provider subject attached to exactly one account."""

    __tablename__ = "account_identities"
    __table_args__ = (
        UniqueConstraint("provider", "subject", name="account_identities_provider_subject_key"),
        # Membership only. `AccountIdentity.for_provider` is the authority on subject
        # *format*, so that adding a provider states its format in one exhaustive `match`
        # rather than in a SQL predicate a migration has to keep in step.
        CheckConstraint(f"provider IN ({_PROVIDER_VALUES})", name="account_identities_provider_check"),
        CheckConstraint("subject = btrim(subject) AND subject <> ''", name="account_identities_subject_check"),
        Index("account_identities_account_provider_idx", "account_id", "provider"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, default=None)
    account_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="account_identities_account_id_fkey", ondelete="CASCADE"),
        nullable=False,
        default=None,
    )
    provider: Mapped[IdentityProvider] = mapped_column(StrEnumText(IdentityProvider), nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str | None] = mapped_column(Text, default=None)
    verified_at: Mapped[Instant | None] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    """Whether this identity appears on the account's public creator profile."""

    avatar_key: Mapped[str | None] = mapped_column(Text, default=None)
    """Provider avatar key, such as a Discord avatar hash. Java avatars use the subject UUID."""

    username: Mapped[str | None] = mapped_column(Text, default=None)
    """Discord username, shown only to staff and the account's owner."""

    @property
    def private_name(self) -> str | None:
        """The identity's name for staff and the account's owner. Public pages use `display_name`."""
        return self.display_name or self.username

    @classmethod
    def for_provider(
        cls,
        provider: IdentityProvider,
        subject: str,
        *,
        display_name: str | None = None,
        verified_at: Instant | None = None,
    ) -> AccountIdentity:
        """Build an identity with a validated provider subject.

        Discord subjects are positive signed 64-bit decimal IDs, except the one Discord
        shares among deleted accounts; Bedrock subjects are positive unsigned 64-bit XUIDs.
        Neither accepts leading zeroes. Java subjects
        are parsed as UUIDs and stored in lowercase, hyphenated form. The database
        checks provider membership and basic whitespace, not these full formats.
        """
        match provider:
            case IdentityProvider.DISCORD:
                if _POSITIVE_DECIMAL.fullmatch(subject) is None or int(subject) >= 2**63:
                    raise ValidationError(
                        md_tr(
                            t"accounts-discord-identity-subjects = Discord "
                            t"identity subjects must be positive signed 64-bit integers, got {subject!r}.",
                        )
                    )
                if int(subject) == DELETED_DISCORD_USER_ID:
                    raise ValidationError(
                        md_tr(t"accounts-discord-deleted-user = Deleted Discord accounts cannot have an identity.")
                    )
                return cls(provider=provider, subject=subject, display_name=display_name, verified_at=verified_at)
            case IdentityProvider.BEDROCK:
                if _POSITIVE_DECIMAL.fullmatch(subject) is None or int(subject) >= 2**64:
                    raise ValidationError(
                        md_tr(
                            t"accounts-bedrock-xuids-unsigned = Bedrock XUIDs must "
                            t"be unsigned 64-bit integers, got {subject!r}.",
                        )
                    )
                return cls(provider=provider, subject=subject, display_name=display_name, verified_at=verified_at)
            case IdentityProvider.JAVA:
                # `UUID` also lowercases and hyphenates, so an uppercase or bare-hex
                # subject from an external API normalizes rather than being rejected.
                try:
                    canonical = str(uuid.UUID(subject))
                except ValueError as error:
                    raise ValidationError(
                        md_tr(
                            t"accounts-java-identity-subjects = Java identity subjects must be UUIDs, got {subject!r}.",
                        )
                    ) from error
                return cls(provider=provider, subject=canonical, display_name=display_name, verified_at=verified_at)

    @classmethod
    def discord(cls, discord_id: int, *, verified_at: Instant | None = None) -> AccountIdentity:
        """Create a canonical Discord identity."""
        return cls.for_provider(IdentityProvider.DISCORD, str(discord_id), verified_at=verified_at)

    @classmethod
    def java(
        cls,
        minecraft_uuid: uuid.UUID,
        *,
        username: str | None = None,
        verified_at: Instant | None = None,
    ) -> AccountIdentity:
        """Create a canonical Java Edition identity."""
        return cls.for_provider(
            IdentityProvider.JAVA, str(minecraft_uuid), display_name=username, verified_at=verified_at
        )

    @classmethod
    def bedrock(
        cls,
        xuid: int,
        *,
        gamertag: str | None = None,
        verified_at: Instant | None = None,
    ) -> AccountIdentity:
        """Create a canonical Bedrock identity from an unsigned XUID."""
        return cls.for_provider(IdentityProvider.BEDROCK, str(xuid), display_name=gamertag, verified_at=verified_at)

    @property
    def discord_id(self) -> int | None:
        """Return the Discord snowflake represented by this identity, if any."""
        return int(self.subject) if self.provider is IdentityProvider.DISCORD else None

    @property
    def java_uuid(self) -> uuid.UUID | None:
        """Return the Java UUID represented by this identity, if any."""
        return uuid.UUID(self.subject) if self.provider is IdentityProvider.JAVA else None


class ClaimedCredit(TypedDict):
    build_id: int
    creator_id: int | None


class AliasClaim(CreatedAtMixin, Base, kw_only=True):
    """An account's request to be credited under a creator alias."""

    __tablename__ = "creator_alias_claims"
    __table_args__ = (
        Index("creator_alias_claims_account_idx", "account_id"),
        Index("creator_alias_claims_resolved_by_idx", "resolved_by_account_id"),
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="creator_alias_claims_status_check",
        ),
        CheckConstraint(
            "(status = 'pending') = (resolved_at IS NULL)",
            name="creator_alias_claims_resolution_complete",
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True, default=None)
    name_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("credited_names.id", name="creator_alias_claims_name_id_fkey", ondelete="CASCADE"),
        nullable=False,
    )
    account_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="creator_alias_claims_account_id_fkey", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[ClaimStatus] = mapped_column(StrEnumText(ClaimStatus), nullable=False, default=ClaimStatus.PENDING)
    resolved_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    resolved_by_account_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="creator_alias_claims_resolved_by_account_id_fkey", ondelete="SET NULL"),
        default=None,
    )

    selected_credits: Mapped[dict[str, ClaimedCredit]] = mapped_column(
        JSONB, default_factory=dict, server_default=text("'{}'::jsonb")
    )
    """Credit IDs selected at filing and the effective owners staff will review."""
    approved_credit_ids: Mapped[list[str]] = mapped_column(
        JSONB, default_factory=list, server_default=text("'[]'::jsonb")
    )

    alias_name: str = ""
    claimant: Account | None = None
    """Claiming account, populated when a staff queue requests it."""


class VerificationCode(Base, kw_only=True):
    """A verification code for linking Java Edition identities."""

    __tablename__ = "verification_codes"
    __table_args__ = (
        CheckConstraint(
            "(reserved_token IS NULL) = (reserved_until IS NULL)",
            name="verification_codes_reservation_complete",
        ),
        # Lookups match on the code alone, so two valid rows with one code would be ambiguous.
        Index("verification_codes_valid_code_key", "code", unique=True, postgresql_where=text("valid")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, default=None)
    minecraft_uuid: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    username: Mapped[str] = mapped_column(Text, nullable=False, default="")
    valid: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    created: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )
    expires: Mapped[Instant] = mapped_column(
        InstantUTC(),
        nullable=False,
        server_default=text("(now() + '00:10:00'::interval)"),
        default_factory=lambda: Instant.now().add(minutes=10),
    )
    reserved_token: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    """Digest of the token holding this code while its consent prompt is open."""

    reserved_until: Mapped[Instant | None] = mapped_column(InstantUTC(), nullable=True, default=None)
    """When the reservation expires and the code becomes available again."""


class VerificationAttempt(Base):
    """Consecutive failed code redemptions for an external identity. A successful redemption resets the count."""

    __tablename__ = "verification_attempts"
    __table_args__ = (
        CheckConstraint(f"provider IN ({_PROVIDER_VALUES})", name="verification_attempts_provider_valid"),
        CheckConstraint("consecutive_failures >= 0", name="verification_attempts_failures_non_negative"),
    )

    provider: Mapped[IdentityProvider] = mapped_column(StrEnumText(IdentityProvider), primary_key=True)
    subject: Mapped[str] = mapped_column(Text, primary_key=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    locked_until: Mapped[Instant | None] = mapped_column(InstantUTC(), nullable=True, default=None)
    updated_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )


class MergeTicket(CreatedAtMixin, Base, kw_only=True):
    """A single-use proof that an account consents to being merged into another account."""

    __tablename__ = "account_merge_tickets"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="account_merge_tickets_expiry_after_creation"),
        CheckConstraint(
            "(offered_to_account_id IS NULL) = (code_digest <> '') "
            "AND offered_to_account_id IS DISTINCT FROM account_id",
            name="account_merge_tickets_code_or_offer",
        ),
        Index("account_merge_tickets_code_digest_idx", "code_digest"),
    )

    account_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="account_merge_tickets_account_id_fkey", ondelete="CASCADE"),
        primary_key=True,
    )
    code_digest: Mapped[str] = mapped_column(Text, nullable=False, default="")
    """Digest of the code shown once when the ticket is minted; empty for an offer."""
    offered_to_account_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="account_merge_tickets_offered_to_account_id_fkey", ondelete="CASCADE"),
        default=None,
    )
    """The only account that may redeem this ticket, or None for a code anyone may redeem."""

    expires_at: Mapped[Instant] = mapped_column(
        InstantUTC(),
        nullable=False,
        default_factory=lambda: Instant.now().add(seconds=MERGE_TICKET_TTL_SECONDS),
    )
    """End of the authentication proof window in which the ticket can be redeemed."""


class ProfileClearAudit(CreatedAtMixin, Base, kw_only=True):
    """Retain staff attribution without retaining the removed profile content."""

    __tablename__ = "profile_clear_audit"

    operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    account_id: Mapped[int] = mapped_column(Integer)
    actor_account_id: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(BigInteger)
