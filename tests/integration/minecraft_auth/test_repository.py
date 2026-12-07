"""PostgreSQL coverage for Minecraft credential rotation, challenge quotas, and identity approval."""

import base64
import hashlib
from collections.abc import AsyncGenerator
from functools import partial
from uuid import UUID

import pytest
from anyio import Event, create_task_group, fail_after, sleep
from sqlalchemy import func, select, text, update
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
    TooManyActiveChallengesError,
)
from squid.core.minecraft_auth.models import (
    PaperInstallation,
    PlayerAuthorizationChallenge,
    PlayerGrant,
)
from squid.core.persistence.advisory_locks import AdvisoryLockNamespace, lock_key
from squid.core.persistence.base import Base
from squid.core.submissions.infrastructure.sponsors import PaperSponsorResolver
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


async def test_targeted_public_sponsor_lookup_isolated_from_unrelated_malformed_profile(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id = await consenting_account(async_session_factory)
    installations, _ = services(async_session_factory)
    valid = await installations(actor=UserActor(account_id=account_id)).register(
        label="Valid public server",
        profile=PublicServerProfile(
            enabled=True,
            display_name="Valid server",
            website_url="https://example.test/server",
            sponsor_opt_in=True,
        ),
    )
    listed_only = await installations(actor=UserActor(account_id=account_id)).register(
        label="Listed server without sponsor consent",
        profile=PublicServerProfile(enabled=True, display_name="Listed only"),
    )
    malformed = await installations(actor=UserActor(account_id=account_id)).register(label="Malformed public server")
    async with async_session_factory.begin() as session:
        await session.execute(
            update(PaperInstallation)
            .where(PaperInstallation.id == malformed.installation.id)
            .values(public_profile_enabled=True, public_display_name=" ", sponsor_opt_in=True)
        )

    sponsor = await PaperSponsorResolver(installations(actor=TEST_WORKER.effective)).resolve(valid.installation.id)

    assert await installations(actor=AnonymousActor()).get_public_server(listed_only.installation.id) is None
    assert sponsor is not None
    assert sponsor.installation_id == valid.installation.id
    assert sponsor.display_name == "Valid server"


async def test_legacy_advisory_fence_blocks_until_rollback_then_enforces_active_bound(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await consenting_account(async_session_factory)
    _, players = services(async_session_factory, max_active_challenges=1)
    await players(actor=TEST_WORKER.effective).start_fabric_challenge(
        java_uuid=JAVA_UUID, pkce_s256_challenge=PKCE_CHALLENGE
    )

    outcomes: list[object] = []
    started = Event()
    finished = Event()

    async def start_challenge() -> None:
        started.set()
        try:
            outcomes.append(
                await players(actor=TEST_WORKER.effective).start_fabric_challenge(
                    java_uuid=JAVA_UUID, pkce_s256_challenge=PKCE_CHALLENGE
                )
            )
        except TooManyActiveChallengesError as error:
            outcomes.append(error)
        finally:
            finished.set()

    async with async_session_factory() as holder:
        transaction = await holder.begin()
        holder_pid = await holder.scalar(select(func.pg_backend_pid()))
        assert holder_pid is not None
        # Reproduce the old unnamespaced key so deployments using either lock scheme still serialize.
        raw_key = f"fabric:{JAVA_UUID}:-".encode()
        legacy_lock_id = int.from_bytes(hashlib.sha256(raw_key).digest()[:8], byteorder="big", signed=True)
        await holder.execute(select(func.pg_advisory_xact_lock(legacy_lock_id)))

        async with create_task_group() as tasks:
            tasks.start_soon(start_challenge)
            await started.wait()
            try:
                # Observe PostgreSQL's waiter before releasing the lock; a task-start signal alone is insufficient.
                await wait_until_advisory_lock_is_blocked(async_session_factory, holder_pid=holder_pid)
                assert not finished.is_set()
            finally:
                await transaction.rollback()
            with fail_after(5):
                await finished.wait()

    assert len(outcomes) == 1
    assert isinstance(outcomes[0], TooManyActiveChallengesError)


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


async def test_other_advisory_namespace_does_not_block_minecraft_challenge(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    other_java_uuid = UUID("55555555-5555-4555-8555-555555555555")
    _, players = services(async_session_factory, max_active_challenges=1)
    outcomes: list[object] = []
    finished = Event()

    async def start_challenge() -> None:
        try:
            outcomes.append(
                await players(actor=TEST_WORKER.effective).start_fabric_challenge(
                    java_uuid=other_java_uuid, pkce_s256_challenge=PKCE_CHALLENGE
                )
            )
        finally:
            finished.set()

    async with async_session_factory() as holder:
        transaction = await holder.begin()
        await lock_key(
            holder,
            f"fabric:{other_java_uuid}:-".encode(),
            namespace=AdvisoryLockNamespace.SUBMISSION_DRAFT_LIFECYCLE,
        )
        async with create_task_group() as tasks:
            tasks.start_soon(start_challenge)
            try:
                with fail_after(5):
                    await finished.wait()
            finally:
                await transaction.rollback()

    assert len(outcomes) == 1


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
