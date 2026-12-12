"""PostgreSQL coverage for Minecraft credential rotation, challenge quotas, and identity approval."""

import base64
import hashlib
from collections.abc import AsyncGenerator
from functools import partial
from uuid import UUID

import pytest
from anyio import fail_after, sleep
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import PRIVACY_NOTICE_VERSION, IdentityProvider
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.actors import AnonymousActor, UserActor
from squid.core.minecraft_auth.application.crypto import MinecraftSecretCodec
from squid.core.minecraft_auth.application.services import InstallationCredentialService, PlayerAuthorizationService
from squid.core.minecraft_auth.domain import PublicServerProfile
from squid.core.minecraft_auth.errors import (
    ChallengeAlreadyExchangedError,
    InvalidInstallationCredentialError,
    InvalidPlayerTokenError,
)
from squid.core.minecraft_auth.models import (
    PaperInstallation,
    PlayerAuthorizationChallenge,
    PlayerGrant,
)
from squid.core.persistence.base import Base
from tests.support.database import TEST_WORKER
from tests.support.schema import model_tables
from tests.support.unit_of_work import transact

pytestmark = pytest.mark.asyncio

NOW = Instant.parse_iso("2026-08-11T12:00:00Z")
JAVA_UUID = UUID("d8de679a-3de4-4cb9-9f11-c961c72a3531")
PKCE_VERIFIER = "correct-verifier-" + "a" * 27
PKCE_CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(PKCE_VERIFIER.encode()).digest()).rstrip(b"=").decode()
_TABLES = model_tables(
    Account,
    AccountIdentity,
    PaperInstallation,
    PlayerAuthorizationChallenge,
    PlayerGrant,
)


@pytest.fixture(autouse=True)
async def minecraft_auth_tables(async_engine: AsyncEngine) -> AsyncGenerator[None]:
    async with async_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=_TABLES)
    try:
        yield
    finally:
        async with async_engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all, tables=_TABLES)


async def consenting_account(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    java_uuid: UUID = JAVA_UUID,
) -> int:
    async with session_factory.begin() as session:
        account = Account(privacy_notice_version=PRIVACY_NOTICE_VERSION, privacy_notice_acknowledged_at=NOW)
        session.add(account)
        await session.flush()
        session.add(
            AccountIdentity(
                account_id=account.id,
                provider=IdentityProvider.JAVA,
                subject=str(java_uuid),
                verified_at=NOW,
            )
        )
        await session.flush()
        return account.id


def services(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    max_active_challenges: int = 5,
) -> tuple[partial[InstallationCredentialService], partial[PlayerAuthorizationService]]:
    accounts = partial(
        SqlAlchemyUnitOfWork, session_factory, TEST_WORKER, verification_code_pepper="unused-verification-code-pepper"
    )
    codec = MinecraftSecretCodec("integration-test-pepper")
    return (
        partial(InstallationCredentialService, codec, clock=lambda: NOW, uow_factory=accounts),
        partial(
            PlayerAuthorizationService,
            codec,
            uow_factory=accounts,
            clock=lambda: NOW,
            max_active_challenges=max_active_challenges,
        ),
    )


async def wait_until_advisory_lock_is_blocked(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    holder_pid: int,
) -> None:
    """Wait until another PostgreSQL backend is blocked by the lock holder."""
    query = text(
        """
        SELECT EXISTS (
            SELECT 1
            FROM pg_stat_activity AS waiting
            WHERE :holder_pid = ANY(pg_blocking_pids(waiting.pid))
              AND waiting.wait_event_type = 'Lock'
              AND waiting.wait_event = 'advisory'
        )
        """
    )
    with fail_after(5):
        while True:
            async with session_factory() as session:
                if await session.scalar(query, {"holder_pid": holder_pid}):
                    return
            await sleep(0)


async def test_fabric_codes_and_token_are_hash_only_and_exchange_is_one_time(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id = await consenting_account(async_session_factory)
    _, players = services(async_session_factory)

    challenge = await players(actor=TEST_WORKER.effective).start_fabric_challenge(
        java_uuid=JAVA_UUID, pkce_s256_challenge=PKCE_CHALLENGE
    )
    await players(actor=UserActor(account_id=account_id)).approve(user_code=challenge.user_code)
    issued = await players(actor=TEST_WORKER.effective).exchange_fabric(
        device_code=challenge.device_code, pkce_verifier=PKCE_VERIFIER
    )

    context = await players(actor=TEST_WORKER.effective).authenticate_fabric_player(issued.token)
    assert (context.account_id, context.java_uuid) == (account_id, JAVA_UUID)
    with pytest.raises(ChallengeAlreadyExchangedError):
        await players(actor=TEST_WORKER.effective).exchange_fabric(
            device_code=challenge.device_code, pkce_verifier=PKCE_VERIFIER
        )

    async with async_session_factory() as session:
        challenge_record = await session.get(PlayerAuthorizationChallenge, challenge.id)
        grant_record = await session.get(PlayerGrant, issued.grant.id)
    assert challenge_record is not None
    assert grant_record is not None
    persisted = challenge_record.device_code_hash + challenge_record.user_code_hash + grant_record.token_hash
    assert challenge.device_code.encode() not in persisted
    assert challenge.user_code.replace("-", "").encode() not in persisted
    assert issued.token.encode() not in persisted


async def test_paper_rotation_atomically_fences_credential_challenge_and_grant(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id = await consenting_account(async_session_factory)
    installations, players = services(async_session_factory)
    first = await installations(actor=UserActor(account_id=account_id)).register(label="Survival")
    await installations(actor=UserActor(account_id=account_id)).update_profile(
        installation_id=first.installation.id,
        profile=PublicServerProfile(enabled=True, display_name="Survival", sponsor_opt_in=True),
    )
    (published,) = await installations(actor=AnonymousActor()).public_servers()
    assert published.installation_id == first.installation.id
    authenticated = await installations(actor=TEST_WORKER.effective).authenticate(first.token)
    challenge = await players(actor=TEST_WORKER.effective).start_paper_challenge(
        installation=authenticated, java_uuid=JAVA_UUID
    )
    await players(actor=UserActor(account_id=account_id)).approve(user_code=challenge.user_code)
    grant = await players(actor=TEST_WORKER.effective).exchange_paper(
        device_code=challenge.device_code, installation=authenticated
    )

    replacement = await installations(actor=UserActor(account_id=account_id)).rotate(installation_id=authenticated.id)

    assert replacement.installation.id == authenticated.id
    assert replacement.installation.credential_version == authenticated.credential_version + 1
    (published_after_rotation,) = await installations(actor=AnonymousActor()).public_servers()
    assert published_after_rotation == published
    with pytest.raises(InvalidInstallationCredentialError):
        await installations(actor=TEST_WORKER.effective).authenticate(first.token)
    with pytest.raises(InvalidPlayerTokenError):
        await players(actor=TEST_WORKER.effective).authenticate_paper_player(grant.token, authenticated)
    async with async_session_factory() as session:
        stored_grant = await session.get(PlayerGrant, grant.grant.id)
    assert stored_grant is not None
    assert stored_grant.revoked_at == NOW


async def test_expired_challenge_does_not_consume_active_quota(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    _, players = services(async_session_factory, max_active_challenges=1)
    expired = await players(actor=TEST_WORKER.effective).start_fabric_challenge(
        java_uuid=JAVA_UUID, pkce_s256_challenge=PKCE_CHALLENGE
    )
    async with async_session_factory.begin() as session:
        await session.execute(
            update(PlayerAuthorizationChallenge)
            .where(PlayerAuthorizationChallenge.id == expired.id)
            .values(created_at=NOW.subtract(minutes=1), expires_at=NOW)
        )

    replacement = await players(actor=TEST_WORKER.effective).start_fabric_challenge(
        java_uuid=JAVA_UUID, pkce_s256_challenge=PKCE_CHALLENGE
    )

    assert replacement.id != expired.id


async def test_account_authorizer_requires_current_consent_and_exact_java_uuid(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id = await consenting_account(async_session_factory)
    authorizer = partial(
        SqlAlchemyUnitOfWork,
        async_session_factory,
        TEST_WORKER,
        verification_code_pepper="unused-verification-code-pepper",
    )
    second_java_uuid = UUID("24d86f82-6193-4886-94af-8bc62994192d")
    async with async_session_factory.begin() as session:
        session.add(
            AccountIdentity(
                account_id=account_id,
                provider=IdentityProvider.JAVA,
                subject=str(second_java_uuid),
                verified_at=NOW,
            )
        )

    assert await transact(authorizer, lambda uow: uow.accounts.account_exists(account_id))
    assert await transact(
        authorizer, lambda uow: uow.accounts.verified_java_identity(account_id=account_id, java_uuid=JAVA_UUID)
    )
    assert await transact(
        authorizer,
        lambda uow: uow.accounts.verified_java_identity(account_id=account_id, java_uuid=second_java_uuid),
    )
    assert not await transact(
        authorizer,
        lambda uow: uow.accounts.verified_java_identity(
            account_id=account_id, java_uuid=UUID("041873ab-65e9-4f44-a225-89d621df8e90")
        ),
    )
    assert not await transact(authorizer, lambda uow: uow.accounts.account_exists(999_999))
    assert not await transact(
        authorizer, lambda uow: uow.accounts.verified_java_identity(account_id=999_999, java_uuid=JAVA_UUID)
    )

    unverified_java_uuid = UUID("44444444-4444-4444-8444-444444444444")
    async with async_session_factory.begin() as session:
        unverified = Account(privacy_notice_version=PRIVACY_NOTICE_VERSION, privacy_notice_acknowledged_at=NOW)
        session.add(unverified)
        await session.flush()
    assert await transact(authorizer, lambda uow: uow.accounts.account_exists(unverified.id))
    assert not await transact(
        authorizer,
        lambda uow: uow.accounts.verified_java_identity(account_id=unverified.id, java_uuid=unverified_java_uuid),
    )

    async with async_session_factory.begin() as session:
        account = await session.scalar(select(Account).where(Account.id == account_id))
        assert account is not None
        account.privacy_notice_version = "outdated"

    assert await transact(authorizer, lambda uow: uow.accounts.account_exists(account_id))
    assert await transact(
        authorizer, lambda uow: uow.accounts.verified_java_identity(account_id=account_id, java_uuid=JAVA_UUID)
    )
