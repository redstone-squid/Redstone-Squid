"""Names that builds credit, and who the credits under them belong to."""

import unicodedata
from dataclasses import dataclass
from uuid import UUID

from squid.core.builds.domain.credits import CreditRole


def fold_creator_name(name: str) -> str:
    """Return the normalized spelling used to compare creator names.

    Normalize Unicode compatibility characters with NFKC, trim surrounding space,
    then casefold. For example, `Straße` and `Strasse` both become `strasse`, and
    full-width letters become their ordinary-width equivalents.

    Store this result rather than recreating it with PostgreSQL lower(). Database
    lowercasing depends on collation and does not implement the same comparison.
    """
    return unicodedata.normalize("NFKC", name).strip().casefold()


@dataclass(frozen=True, slots=True)
class CreditedNameCount:
    """A creator name held by an account, with how many builds carry it."""

    name: str
    build_count: int = 0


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

    owners: tuple[CreditedNameOwner, ...]
    """Visible owners, most builds first. Hidden profiles are left out."""
    unlinked: tuple[UnlinkedCredit, ...]
    """Credits without any owner, newest build first."""
    unattributed_build_count: int
    """Builds with a credit under the name that no visible owner holds, including hidden profiles' credits."""
    pending_credit_ids: frozenset[UUID]
    """Credits the viewer's own pending claims cover; empty for anonymous viewers."""
