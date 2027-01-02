"""Self-account routes use account identity for browser, CLI and Minecraft callers.

These tests also cover public identity/profile projections and Minecraft rename results.
"""

from dataclasses import replace
from typing import Any, cast, override
from uuid import UUID

import pytest
from whenever import Instant

from squid.api.security import UNBOUNDED, Caller
from squid.api.v1.accounts import (
    get_me,
    refresh_minecraft_identity,
    resolve_account,
)
from squid.core.accounts.domain import (
    PRIVACY_NOTICE_VERSION,
    IdentityProvider,
    IdentityRefresh,
    PrivacyNoticeReceipt,
)
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.creators.models import Creator
from squid.core.errors import AuthenticationError
from tests.support.accounts import InMemoryAccountService

JAVA_UUID = UUID("11111111-1111-1111-1111-111111111111")
CREATOR_ID = UUID("22222222-2222-4222-8222-222222222222")
NOW = Instant.from_utc(2026, 8, 16)


def _account(*, discord: bool = True) -> Account:
    identities = [replace(AccountIdentity.java(JAVA_UUID, username="Steve"), id=2)]
    if discord:
        identities.insert(0, replace(AccountIdentity.discord(7), id=1))
    return Account(
        identities=tuple(identities),
        consent=PrivacyNoticeReceipt(PRIVACY_NOTICE_VERSION, NOW),
        id=1,
        created_at=NOW,
        public_account_id=CREATOR_ID,
    )


class AccountRecorder(InMemoryAccountService):
    def __init__(
        self,
        *,
        account: Account | None = None,
        profile: Creator | None = None,
        refresh: IdentityRefresh | None = None,
    ) -> None:
        super().__init__(actor=_caller().to_actor())
        self.account = account or _account()
        self.repository.accounts[1] = self.account
        self.repository.profiles[1] = profile or Creator(account_id=1)
        self.refresh = refresh
        self.consent_grants: list[int] = []
        self.refreshes: list[tuple[int, UUID | None]] = []

    @override
    async def set_discord_build_indexing(self, *, enabled: bool) -> None:
        assert self._actor.require_account_id() == self.account.id
        self.account.discord_build_indexing_enabled = enabled

    @override
    async def refresh_java_identity(self, account_id: int, *, java_uuid: UUID | None = None) -> IdentityRefresh:
        self.refreshes.append((account_id, java_uuid))
        assert self.refresh is not None
        return self.refresh


def _accounts(
    *,
    account: Account | None = None,
    profile: Creator | None = None,
    refresh: IdentityRefresh | None = None,
) -> AccountRecorder:
    return AccountRecorder(account=account, profile=profile, refresh=refresh)


def _identity_of(response: Any, provider: IdentityProvider) -> Any:
    return next((identity for identity in response.identities if identity.provider is provider), None)


def _caller(kind: str = "account") -> Caller:
    """An account-backed caller without a Discord-specific identity."""
    return Caller(kind=cast(Any, kind), subject=f"{kind}:1", nodes=UNBOUNDED, account_id=1)


async def test_a_cli_caller_can_read_its_own_account() -> None:
    """A Java-only account remains readable through its CLI credential."""
    accounts = _accounts(account=_account(discord=False))
    response = (await get_me.fn(accounts, _caller("cli"))).content
    assert response.id == CREATOR_ID
    assert _identity_of(response, IdentityProvider.DISCORD) is None
    assert _identity_of(response, IdentityProvider.JAVA).display_name == "Steve"


async def test_a_caller_without_an_account_is_rejected() -> None:
    anonymous = Caller(kind="anonymous", subject="anonymous")
    with pytest.raises(AuthenticationError):
        await get_me.fn(_accounts(), anonymous)


async def test_refresh_reports_a_rename() -> None:
    refresh = IdentityRefresh(
        account_id=1,
        java_uuid=JAVA_UUID,
        current_name="NewName",
        previous_name="OldName",
    )
    accounts = _accounts(refresh=refresh)
    response = await refresh_minecraft_identity.fn(_caller(), 1, accounts, _reservation=None)
    assert accounts.refreshes == [(1, None)]
    assert response.renamed is True
    assert response.previous_ign == "OldName"
    assert response.ign == "NewName"


async def test_me_needs_an_account() -> None:
    with pytest.raises(AuthenticationError):
        await resolve_account("me", _accounts(), Caller(kind="service", subject="service", nodes=UNBOUNDED))
