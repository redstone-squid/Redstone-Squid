"""Browser-session doubles using Discord and Bedrock identity namespaces.

The Bedrock provider exercises provider selection without an external OAuth service
or a test-only member in the production identity enum.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import override
from uuid import UUID

from whenever import Instant

from squid.core.accounts.application import AccountService
from squid.core.accounts.domain import IdentityProvider, PrivacyNoticeReceipt
from squid.core.accounts.models import Account, MergeTicket
from squid.core.auth.application.providers import VerifiedIdentity
from squid.core.auth.domain.sessions import WebSessionIdentity
from squid.core.auth.models.sessions import OAuthState, WebSession

HOLDER_PUBLIC_ID = UUID("44444444-4444-4444-8444-444444444444")


@dataclass
class AccountServiceRecorder(AccountService):
    account_id: int = 42
    identities: list[tuple[IdentityProvider, str]] = field(default_factory=list)
    offers: list[tuple[int, int]] = field(default_factory=list)

    async def get_by_identity(self, provider: IdentityProvider, subject: str) -> Account | None:
        return Account(id=self.account_id, public_account_id=HOLDER_PUBLIC_ID)

    async def offer_merge(
        self, *, surviving_account_id: int, absorbed_account_id: int, ttl_seconds: int
    ) -> MergeTicket:
        self.offers.append((absorbed_account_id, surviving_account_id))
        return MergeTicket(account_id=absorbed_account_id, offered_to_account_id=surviving_account_id)

    async def record_username(self, provider: IdentityProvider, subject: str, username: str) -> None: ...

    async def record_avatar_key(self, provider: IdentityProvider, subject: str, avatar_key: str | None) -> None: ...

    async def link_browser_identity(self, account_id: int, provider: IdentityProvider, subject: str) -> bool:
        self.identities.append((provider, subject))
        return account_id == self.account_id

    @override
    async def get_or_create_identity(
        self, provider: IdentityProvider, subject: str, *, consent: PrivacyNoticeReceipt | None = None
    ) -> Account:
        del consent
        self.identities.append((provider, subject))
        return Account(id=self.account_id)


class SessionRepository:
    """Store one OAuth state and one session in memory.

    Saving another state or session replaces the previous one. Authentication always
    reports consent_pending=False; consent behavior is outside this fake.
    """

    def __init__(self) -> None:
        self.state: OAuthState | None = None
        self.token_hash: bytes | None = None
        self.account_id: int | None = None
        self.expires_at: Instant | None = None

    async def save_state(self, state: OAuthState) -> None:
        self.state = state

    async def consume_state(self, state: str, *, now: Instant) -> OAuthState | None:
        if self.state is None or self.state.state != state or self.state.expires_at <= now:
            return None
        saved, self.state = self.state, None
        return saved

    async def create_session(
        self,
        *,
        token_hash: bytes,
        account_id: int,
        expires_at: Instant,
        user_agent: str | None,
    ) -> str:
        del user_agent
        self.token_hash = token_hash
        self.account_id = account_id
        self.expires_at = expires_at
        return "session-id"

    async def authenticate(self, token_hash: bytes, *, now: Instant, seen_before: Instant) -> WebSessionIdentity | None:
        if (
            token_hash != self.token_hash
            or self.account_id is None
            or self.expires_at is None
            or self.expires_at <= now
        ):
            return None
        return WebSessionIdentity("session-id", self.account_id, Instant.now())

    async def revoke(self, token_hash: bytes, *, now: Instant) -> None:
        del now
        if token_hash == self.token_hash:
            self.token_hash = None

    # Listing, signing out and purging sessions are covered against PostgreSQL.
    async def list_active(self, account_id: int, *, now: Instant) -> Sequence[WebSession]:
        raise NotImplementedError

    async def revoke_owned(self, account_id: int, *, now: Instant, session_id: UUID) -> bool:
        raise NotImplementedError

    async def revoke_others(self, account_id: int, *, now: Instant, keep_session_id: UUID) -> int:
        raise NotImplementedError

    async def delete_ended(self, cutoff: Instant) -> int:
        raise NotImplementedError


class FakeXboxOAuthProvider:
    """Return a fixed Bedrock identity and record each code exchange."""

    slug = "bedrock"
    provider = IdentityProvider.BEDROCK

    def __init__(self, *, subject: str = "2535465049322445") -> None:
        self._subject = subject
        self.exchanges: list[tuple[str, str]] = []

    def authorize_url(self, *, state: str, code_challenge: str) -> str:
        return f"https://xbox.example/authorize?state={state}&code_challenge={code_challenge}"

    async def fetch_identity(self, *, code: str, code_verifier: str) -> VerifiedIdentity:
        self.exchanges.append((code, code_verifier))
        return VerifiedIdentity(self.provider, self._subject, "Gamertag")
