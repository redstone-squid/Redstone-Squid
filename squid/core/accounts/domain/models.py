"""Connect external sign-in identities and creator credit to one Squid account.

An account is the internal owner of submissions, preferences, and permissions.
An external identity is a provider and its stable subject, such as Discord plus
a user ID or Java plus a UUID. Several identities can belong to one account.

A creator alias is a name credited on builds. Claiming it associates that credit
with an account; it is separate from the identities used to sign in and from the
profile's editable display name. Renaming or unlinking a sign-in identity does
not remove credit previously claimed under an alias.

Linking adds a verified identity to an account. Merging combines two existing
accounts: the surviving account keeps its ID, while the absorbed account's public
creator ID becomes a redirect.
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING
from uuid import UUID

from whenever import Instant

from squid.core.builds.domain.credits import CreditRole

_POSITIVE_DECIMAL = re.compile(r"[1-9][0-9]*")
"""ASCII decimal without a leading zero.

str.isdigit() also accepts non-ASCII digits, which would give an identifier more
than one spelling."""

ACCOUNT_PROOF_MAX_AGE_SECONDS = 10 * 60
"""Maximum age of the sign-in behind an irreversible account merge or deletion."""


MERGE_CODE_BYTES = 5
"""Random bytes in a merge code, rendered as eight base32 characters.

The short code is intended for typing between sessions. One live ticket per
account, expiry, and route rate limits restrict guessing."""

MERGE_TICKET_TTL_SECONDS = 10 * 60
"""Lifetime of a merge ticket, matching ACCOUNT_PROOF_MAX_AGE_SECONDS.

Ticket creation supplies the absorbed account's proof timestamp during a merge."""


@dataclass(frozen=True, slots=True)
class MergePreview:
    """The identities and build credits that a merge would move, shown before confirmation."""

    absorbed_public_account_id: UUID
    alias_names: tuple[str, ...] = ()
    identity_count: int = 0
    build_count: int = 0


def fold_creator_name(name: str) -> str:
    """Return the normalized spelling used to compare creator names.

    Normalize Unicode compatibility characters with NFKC, trim surrounding space,
    then casefold. For example, `Straße` and `Strasse` both become `strasse`, and
    full-width letters become their ordinary-width equivalents.

    Store this result rather than recreating it with PostgreSQL lower(). Database
    lowercasing depends on collation and does not implement the same comparison.
    """
    return unicodedata.normalize("NFKC", name).strip().casefold()


class IdentityProvider(StrEnum):
    """An independently verified external identity namespace."""

    DISCORD = "discord"
    JAVA = "java"
    BEDROCK = "bedrock"

    @property
    def signs_in(self) -> bool:
        """Whether a browser can sign in with this identity; Discord is the only OAuth provider today."""
        return self is IdentityProvider.DISCORD


@dataclass(frozen=True, slots=True)
class RecentAccountProof:
    """Evidence that the caller recently authenticated one account."""

    account_id: int
    verified_at: Instant

    def is_recent_at(self, now: Instant, *, max_age_seconds: int = ACCOUNT_PROOF_MAX_AGE_SECONDS) -> bool:
        """Return whether this proof is recent enough for an irreversible account change."""
        age = (now - self.verified_at).total("seconds")
        return 0 <= age <= max_age_seconds


class CreditRetention(StrEnum):
    """What account deletion does with build credits that name the account."""

    KEEP_NAME = "keep_name"
    """Keep the credited name as plain text, unlinked from any account or provider identity."""
    REMOVE = "remove"
    """Remove the credits; the builds stay published without them."""


@dataclass(frozen=True, slots=True)
class AccountMerge:
    """The stable identities resulting from a completed account merge."""

    surviving_account_id: int
    absorbed_account_id: int
    surviving_public_account_id: UUID
    redirected_public_account_id: UUID


@dataclass(frozen=True, slots=True)
class IdentityDetails:
    """Provider identity details, without stored verification or private account data."""

    provider: IdentityProvider
    subject: str
    display_name: str | None = None


class ClaimMethod(StrEnum):
    """How an alias came to be attached to an account."""

    VERIFIED_IGN = "verified_ign"
    STAFF_APPROVED = "staff_approved"
    MIGRATED = "migrated"


class ClaimStatus(StrEnum):
    """Review state of an explicit alias claim."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class CreatorProfile:
    """A stable public identity grouping every alias claimed by one account."""

    public_id: UUID
    aliases: tuple[str, ...]
    canonical_public_id: UUID | None = None

    @property
    def was_redirected(self) -> bool:
        """Whether the requested public identifier belonged to a merged account."""
        return self.canonical_public_id is not None and self.canonical_public_id != self.public_id


@dataclass(frozen=True, slots=True)
class IdentityRefresh:
    """The result of updating a Java identity's name and creator credit.

    Retained aliases remain credited after a rename. A name held by another account
    appears as contested_alias, with opened_claim identifying the staff review request.
    """

    account_id: int
    java_uuid: UUID
    current_name: str
    previous_name: str | None = None
    claimed_alias: CreatorAlias | None = None
    retained_alias_names: tuple[str, ...] = ()
    contested_alias: CreatorAlias | None = None
    opened_claim: AliasClaim | None = None

    @property
    def renamed(self) -> bool:
        """Whether the verified name differs from the one previously stored."""
        return self.previous_name is not None and self.previous_name != self.current_name

    @property
    def is_contested(self) -> bool:
        """Whether the new name is credited to a different account, pending staff review."""
        return self.contested_alias is not None


@dataclass(frozen=True, slots=True)
class VerificationCode:
    """A currently redeemable code identifying one verified Java identity."""

    minecraft_uuid: UUID
    username: str


def _identity_order(identity: AccountIdentity) -> tuple[bool, int, str]:
    # ORM identity columns may still be None before flush.
    return identity.id is not None, identity.id or 0, identity.subject  # pyright: ignore[reportUnnecessaryComparison]


@dataclass(frozen=True, slots=True)
class UnlinkedCredit:
    """A published credit that no account owns yet, so anyone may claim it."""

    credit_id: UUID
    build_id: int
    role: CreditRole


@dataclass(frozen=True, slots=True)
class CreditedNameOwner:
    """A visible creator owning some of the credits under a name."""

    account_id: UUID
    name: str
    avatar_url: str | None
    build_count: int


@dataclass(frozen=True, slots=True)
class CreditedNameOwnership:
    """Who the published credits under one creator name belong to."""

    account_id: UUID | None
    """The public account owning every credit, or None when any credit has no visible owner."""
    owners: tuple[CreditedNameOwner, ...]
    """Visible owners, most builds first. Hidden profiles are left out."""
    unlinked: tuple[UnlinkedCredit, ...]
    """Credits without any owner, newest build first."""
    pending_credit_ids: frozenset[UUID]
    """Credits the viewer's own pending claims cover; empty for anonymous viewers."""


@dataclass(frozen=True, slots=True)
class CreditPreview:
    """The creator credit a link is about to affect."""

    name: str
    build_count: int
    held_by_public_account_id: UUID | None = None
    """Public ID of the current holder, or None if the name is unclaimed.

    Linking claims an unclaimed name. If another creator holds it, linking opens
    a staff claim without moving the credit. Ownership is rechecked at commit.
    """

    @property
    def is_contested(self) -> bool:
        """Whether another creator already holds this name."""
        return self.held_by_public_account_id is not None


@dataclass(frozen=True, slots=True)
class LinkPreview:
    """The Java identity and creator credit associated with a verification code.

    The preview contains no caller identity; `conflict_with` checks it against the
    account receiving the link.
    """

    java_uuid: UUID
    username: str
    credit: CreditPreview | None = None
    """`None` when no build credits this name yet, so there is nothing to move."""

    java_uuid_held_elsewhere: bool = False

    def conflict_with(self, existing_java: Sequence[AccountIdentity]) -> UUID | None:
        """Return the first Java UUID, in persistence order, that blocks linking this one.

        The receiving account's own different Java identity is reported first, because unlinking
        it is what the user must do. Relinking the same UUID is how a renamed player refreshes
        their name, so it never conflicts.
        """
        if mismatched := next((identity for identity in existing_java if identity.java_uuid != self.java_uuid), None):
            return mismatched.java_uuid
        if self.java_uuid_held_elsewhere and not existing_java:
            return self.java_uuid
        return None


@dataclass(frozen=True, slots=True)
class LinkReservation:
    """A temporary hold on a verification code and the token needed to release or use it.

    The hold lets a consent prompt show the code's identity before consuming it.
    It reserves the code, not creator credit: ownership is checked again when the
    link commits. The token identifies the hold without recording its caller.
    """

    token: str
    expires_at: Instant
    preview: LinkPreview


if TYPE_CHECKING:
    from squid.core.accounts.models import AccountIdentity, AliasClaim, CreatorAlias
