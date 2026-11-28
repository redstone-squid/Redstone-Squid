"""Authorize Minecraft clients to act for a verified Java identity.

A Paper installation represents a server plugin registered by a Squid account.
Its credential authenticates the server, but a separate player grant is needed
to act for a player. Fabric is a client-side mod and obtains player grants
without a server installation credential.

Both player flows start a temporary authorization challenge for a Java UUID.
The player approves its user code through an authenticated account that owns
that verified UUID. The initiating client exchanges its secret device code for
a short-lived player token. Paper also proves the same installation credential;
Fabric supplies the PKCE verifier whose hash it gave when starting the challenge.

A credential version identifies one installation secret. Rotating that secret
advances the version and invalidates challenges and grants bound to the old one.
"""

import hmac
from collections.abc import Callable
from uuid import UUID, uuid4

from whenever import Instant

from squid.core.accounts.errors import AccountNotFoundError
from squid.core.actors import ActingContext, application_operation
from squid.core.errors import InvalidStateError, ValidationError
from squid.core.i18n import tr
from squid.core.minecraft_auth.application.crypto import (
    MAX_INSTALLATION_ID_CHARS,
    MAX_INSTALLATION_SECRET_CHARS,
    MIN_INSTALLATION_ID_CHARS,
    MIN_INSTALLATION_SECRET_CHARS,
    MinecraftSecretCodec,
    SecretPurpose,
)
from squid.core.minecraft_auth.application.ports import MinecraftAuthorizationUnitOfWork
from squid.core.minecraft_auth.domain import (
    AuthenticatedPaperInstallation,
    IssuedInstallationCredential,
    IssuedPlayerChallenge,
    IssuedPlayerGrant,
    MinecraftClientOrigin,
    MinecraftPlayerContext,
    PlayerChallengePreview,
    PlayerGrantSummary,
    PublicServerProfile,
    PublishedPaperServer,
)
from squid.core.minecraft_auth.errors import (
    AuthorizationPendingError,
    ChallengeAlreadyExchangedError,
    ChallengeApprovalDeniedError,
    ChallengeExpiredError,
    InstallationUnavailableError,
    InvalidChallengeError,
    InvalidInstallationCredentialError,
    InvalidPkceError,
    InvalidPlayerTokenError,
)
from squid.core.minecraft_auth.models import PaperInstallation, PlayerAuthorizationChallenge, PlayerGrant
from squid.core.unit_of_work import UnitOfWorkFactory

CHALLENGE_LIFETIME_SECONDS = 10 * 60
PLAYER_GRANT_LIFETIME_SECONDS = 5 * 60
POLLING_INTERVAL_SECONDS = 3
MAX_ACTIVE_CHALLENGES = 5


class InstallationCredentialService:
    """Register, rotate, revoke, and authenticate account-owned Paper servers."""

    def __init__(
        self,
        codec: MinecraftSecretCodec,
        *,
        uow_factory: UnitOfWorkFactory[MinecraftAuthorizationUnitOfWork],
        clock: Callable[[], Instant] = Instant.now,
        new_uuid: Callable[[], UUID] = uuid4,
    ) -> None:
        self._uow_factory = uow_factory
        self._codec = codec
        self._clock = clock
        self._new_uuid = new_uuid

    async def register(
        self, *, context: ActingContext, label: str, profile: PublicServerProfile | None = None
    ) -> IssuedInstallationCredential:
        """Create an installation and disclose its high-entropy credential once."""
        owner_account_id = context.effective.require_account_id()
        with context.scope():
            async with self._uow_factory() as uow:
                if not await uow.accounts.account_exists(owner_account_id):
                    raise AccountNotFoundError(owner_account_id)
                normalized_label = _installation_label(label)
                issued_at = self._clock()
                secret = self._codec.random_secret()
                installation = await uow.minecraft_authorization.add_installation(
                    PaperInstallation(
                        id=self._new_uuid(),
                        owner_account_id=owner_account_id,
                        label=normalized_label,
                        secret_hash=self._codec.digest(SecretPurpose.INSTALLATION, secret),
                        credential_version=1,
                        profile=profile or PublicServerProfile(),
                        created_at=issued_at,
                    )
                )
                result = IssuedInstallationCredential(
                    installation=installation,
                    token=self._codec.installation_token(installation.id, secret),
                )
                await uow.commit()
                return result

    async def rotate(self, *, context: ActingContext, installation_id: UUID) -> IssuedInstallationCredential:
        """Replace the installation secret and invalidate its outstanding challenges and grants."""
        owner_account_id = context.effective.require_account_id()
        with context.scope():
            async with self._uow_factory() as uow:
                secret = self._codec.random_secret()
                installation = await uow.minecraft_authorization.rotate_installation(
                    installation_id=installation_id,
                    owner_account_id=owner_account_id,
                    secret_hash=self._codec.digest(SecretPurpose.INSTALLATION, secret),
                    rotated_at=self._clock(),
                )
                if installation is None:
                    raise InstallationUnavailableError
                result = IssuedInstallationCredential(
                    installation=installation,
                    token=self._codec.installation_token(installation.id, secret),
                )
                await uow.commit()
                return result

    async def revoke(self, *, context: ActingContext, installation_id: UUID) -> PaperInstallation:
        """Revoke an installation and every challenge or grant bound to it."""
        owner_account_id = context.effective.require_account_id()
        with context.scope():
            async with self._uow_factory() as uow:
                installation = await uow.minecraft_authorization.revoke_installation(
                    installation_id=installation_id,
                    owner_account_id=owner_account_id,
                    revoked_at=self._clock(),
                )
                if installation is None:
                    raise InstallationUnavailableError
                await uow.commit()
                return installation

    async def list_owned(self, *, context: ActingContext) -> tuple[PaperInstallation, ...]:
        """List the account's installations, including revoked entries, oldest first.

        Returned models contain credential digests. Use a response projection before
        sending them to a client.
        """
        owner_account_id = context.effective.require_account_id()
        with context.scope():
            async with self._uow_factory() as uow:
                return await uow.minecraft_authorization.list_installations(owner_account_id)

    async def update_profile(
        self, *, context: ActingContext, installation_id: UUID, profile: PublicServerProfile
    ) -> PaperInstallation:
        """Replace explicit public-profile and sponsor preferences without rotating credentials."""
        owner_account_id = context.effective.require_account_id()
        with context.scope():
            async with self._uow_factory() as uow:
                installation = await uow.minecraft_authorization.update_installation_profile(
                    installation_id=installation_id,
                    owner_account_id=owner_account_id,
                    profile=profile,
                )
                if installation is None:
                    raise InstallationUnavailableError
                await uow.commit()
                return installation

    async def authenticate(self, token: str) -> AuthenticatedPaperInstallation:
        """Authenticate a Paper server without granting any player authority."""
        async with self._uow_factory() as uow:
            parsed = self._codec.parse_installation_token(token)
            if parsed is None:
                raise InvalidInstallationCredentialError
            installation_id, secret = parsed
            installation = await uow.minecraft_authorization.get_installation(installation_id)
            now = self._clock()
            if (
                installation is None
                or not installation.is_active_at(now)
                or not hmac.compare_digest(
                    installation.secret_hash,
                    self._codec.digest(SecretPurpose.INSTALLATION, secret),
                )
            ):
                raise InvalidInstallationCredentialError
            return AuthenticatedPaperInstallation(
                id=installation.id,
                owner_account_id=installation.owner_account_id,
                credential_version=installation.credential_version,
            )

    async def authenticate_headers(
        self,
        installation_id: str | None,
        installation_secret: str | None,
    ) -> AuthenticatedPaperInstallation:
        """Authenticate a Paper installation ID and secret supplied as separate headers.

        Malformed, missing, and incorrect values all raise
        InvalidInstallationCredentialError.
        """
        if installation_id is None or installation_secret is None:
            raise InvalidInstallationCredentialError
        if not MIN_INSTALLATION_ID_CHARS <= len(installation_id) <= MAX_INSTALLATION_ID_CHARS:
            raise InvalidInstallationCredentialError
        if not MIN_INSTALLATION_SECRET_CHARS <= len(installation_secret) <= MAX_INSTALLATION_SECRET_CHARS:
            raise InvalidInstallationCredentialError
        try:
            parsed_id = UUID(installation_id)
        except ValueError:
            raise InvalidInstallationCredentialError from None
        return await self.authenticate(self._codec.installation_token(parsed_id, installation_secret))

    @application_operation
    async def public_servers(self, *, context: ActingContext) -> tuple[PublishedPaperServer, ...]:
        """Return only safe projections for installations that explicitly opted into listing."""
        async with self._uow_factory() as uow:
            return await uow.minecraft_authorization.list_public_servers()

    @application_operation
    async def get_public_server(self, installation_id: UUID, *, context: ActingContext) -> PublishedPaperServer | None:
        """Return one active, public, sponsor-enabled installation without scanning unrelated profiles."""
        async with self._uow_factory() as uow:
            return await uow.minecraft_authorization.get_public_server(installation_id)


class PlayerAuthorizationService:
    """Issue short-lived grants for verified Java identities through Paper or Fabric.

    Approval and authentication check ownership of the Java
    UUID. Paper grants also belong to one installation credential version, so
    rotating that credential invalidates earlier grants. Fabric exchanges require
    the verifier for the challenge supplied at the start of authorization.
    """

    def __init__(
        self,
        codec: MinecraftSecretCodec,
        *,
        uow_factory: UnitOfWorkFactory[MinecraftAuthorizationUnitOfWork],
        clock: Callable[[], Instant] = Instant.now,
        new_uuid: Callable[[], UUID] = uuid4,
        challenge_lifetime_seconds: int = CHALLENGE_LIFETIME_SECONDS,
        grant_lifetime_seconds: int = PLAYER_GRANT_LIFETIME_SECONDS,
        max_active_challenges: int = MAX_ACTIVE_CHALLENGES,
    ) -> None:
        if min(challenge_lifetime_seconds, grant_lifetime_seconds, max_active_challenges) <= 0:
            msg = tr(
                t"minecraft-auth-minecraft-authorization-limits = Minecraft authorization limits must be positive."
            )
            raise InvalidStateError(msg)
        self._uow_factory = uow_factory
        self._codec = codec
        self._clock = clock
        self._new_uuid = new_uuid
        self._challenge_lifetime_seconds = challenge_lifetime_seconds
        self._grant_lifetime_seconds = grant_lifetime_seconds
        self._max_active_challenges = max_active_challenges

    async def start_paper_challenge(
        self,
        *,
        installation: AuthenticatedPaperInstallation,
        java_uuid: UUID,
    ) -> IssuedPlayerChallenge:
        """Start a challenge bound to an authenticated Paper credential version."""
        return await self._start_challenge(
            origin=MinecraftClientOrigin.PAPER,
            java_uuid=java_uuid,
            installation=installation,
            pkce_s256_challenge=None,
        )

    async def start_fabric_challenge(
        self,
        *,
        java_uuid: UUID,
        pkce_s256_challenge: str,
    ) -> IssuedPlayerChallenge:
        """Start a Fabric challenge whose exchange requires an RFC 7636 S256 verifier."""
        challenge = self._codec.validate_s256_challenge(pkce_s256_challenge)
        return await self._start_challenge(
            origin=MinecraftClientOrigin.FABRIC,
            java_uuid=java_uuid,
            installation=None,
            pkce_s256_challenge=challenge,
        )

    async def preview(self, *, context: ActingContext, user_code: str) -> PlayerChallengePreview:
        """Describe a live challenge to the account about to approve it, without approving it."""
        account_id = context.effective.require_account_id()
        with context.scope():
            async with self._uow_factory() as uow:
                challenge = await self._approvable_challenge(uow, user_code)
                identity = await uow.accounts.verified_java_identity(
                    account_id=account_id, java_uuid=challenge.java_uuid
                )
                installation = (
                    None
                    if challenge.installation_id is None
                    else await uow.minecraft_authorization.get_installation(challenge.installation_id)
                )
                return PlayerChallengePreview(
                    java_uuid=challenge.java_uuid,
                    player_name=None if identity is None else identity.display_name,
                    owned=identity is not None,
                    origin=challenge.origin,
                    server_label=None if installation is None else installation.label,
                    expires_at=challenge.expires_at,
                    approved_at=challenge.approved_at,
                )

    async def approve(self, *, context: ActingContext, user_code: str) -> PlayerAuthorizationChallenge:
        """Approve a challenge only if the account owns its verified Java UUID."""
        account_id = context.effective.require_account_id()
        with context.scope():
            async with self._uow_factory() as uow:
                challenge = await self._approvable_challenge(uow, user_code)
                if (
                    await uow.accounts.verified_java_identity(account_id=account_id, java_uuid=challenge.java_uuid)
                    is None
                ):
                    raise ChallengeApprovalDeniedError
                result = await uow.minecraft_authorization.approve_challenge(
                    challenge_id=challenge.id,
                    account_id=account_id,
                    approved_at=self._clock(),
                )
                await uow.commit()
                return result

    async def exchange_paper(
        self,
        *,
        device_code: str,
        installation: AuthenticatedPaperInstallation,
    ) -> IssuedPlayerGrant:
        """Exchange an approved Paper challenge on the same authenticated installation credential version."""
        async with self._uow_factory() as uow:
            challenge = await self._challenge_for_exchange(uow, device_code)
            if (
                challenge.origin is not MinecraftClientOrigin.PAPER
                or challenge.installation_id != installation.id
                or challenge.installation_credential_version != installation.credential_version
            ):
                raise InvalidChallengeError
            result = await self._exchange(uow, challenge, device_code)
            await uow.commit()
            return result

    async def exchange_fabric(self, *, device_code: str, pkce_verifier: str) -> IssuedPlayerGrant:
        """Exchange an approved Fabric challenge after proving the S256 verifier."""
        async with self._uow_factory() as uow:
            challenge = await self._challenge_for_exchange(uow, device_code)
            if (
                challenge.origin is not MinecraftClientOrigin.FABRIC
                or challenge.pkce_s256_challenge is None
                or not self._codec.verify_s256(challenge.pkce_s256_challenge, pkce_verifier)
            ):
                raise InvalidPkceError
            result = await self._exchange(uow, challenge, device_code)
            await uow.commit()
            return result

    async def authenticate_paper_player(
        self,
        token: str,
        installation: AuthenticatedPaperInstallation,
    ) -> MinecraftPlayerContext:
        """Authenticate a Paper player token only on its bound installation credential version."""
        async with self._uow_factory() as uow:
            context, grant = await self._authenticate(uow, token)
            if (
                grant.origin is not MinecraftClientOrigin.PAPER
                or grant.installation_id != installation.id
                or grant.installation_credential_version != installation.credential_version
            ):
                raise InvalidPlayerTokenError
            current_installation = await uow.minecraft_authorization.get_installation(installation.id)
            if (
                current_installation is None
                or not current_installation.is_active_at(self._clock())
                or current_installation.credential_version != installation.credential_version
            ):
                raise InvalidPlayerTokenError
            return context

    async def authenticate_fabric_player(self, token: str) -> MinecraftPlayerContext:
        """Authenticate a player token only when it was issued through the Fabric flow."""
        async with self._uow_factory() as uow:
            context, grant = await self._authenticate(uow, token)
            if grant.origin is not MinecraftClientOrigin.FABRIC:
                raise InvalidPlayerTokenError
            return context

    async def list_active_grants(self, *, context: ActingContext) -> tuple[PlayerGrantSummary, ...]:
        account_id = context.effective.require_account_id()
        with context.scope():
            async with self._uow_factory() as uow:
                return await uow.minecraft_authorization.list_active_grants(account_id=account_id, now=self._clock())

    async def revoke_grant(self, *, context: ActingContext, grant_id: UUID) -> bool:
        """Revoke one player grant if it belongs to the signed-in account."""
        account_id = context.effective.require_account_id()
        with context.scope():
            async with self._uow_factory() as uow:
                result = await uow.minecraft_authorization.revoke_grant(
                    grant_id=grant_id,
                    account_id=account_id,
                    revoked_at=self._clock(),
                )
                await uow.commit()
                return result

    async def revoke_account_grants(self, *, context: ActingContext) -> int:
        """Revoke every outstanding Minecraft player grant for an account."""
        account_id = context.effective.require_account_id()
        with context.scope():
            async with self._uow_factory() as uow:
                result = await uow.minecraft_authorization.revoke_account_grants(
                    account_id=account_id, revoked_at=self._clock()
                )
                await uow.commit()
                return result

    async def _start_challenge(
        self,
        *,
        origin: MinecraftClientOrigin,
        java_uuid: UUID,
        installation: AuthenticatedPaperInstallation | None,
        pkce_s256_challenge: str | None,
    ) -> IssuedPlayerChallenge:
        async with self._uow_factory() as uow:
            now = self._clock()
            device_code = self._codec.random_secret()
            user_code = self._codec.random_user_code()
            normalized_user_code = self._codec.normalize_user_code(user_code)
            challenge = await uow.minecraft_authorization.add_challenge(
                PlayerAuthorizationChallenge(
                    id=self._new_uuid(),
                    device_code_hash=self._codec.digest(SecretPurpose.DEVICE_CODE, device_code),
                    user_code_hash=self._codec.digest(SecretPurpose.USER_CODE, normalized_user_code),
                    origin=origin,
                    java_uuid=java_uuid,
                    installation_id=None if installation is None else installation.id,
                    installation_credential_version=None if installation is None else installation.credential_version,
                    pkce_s256_challenge=pkce_s256_challenge,
                    created_at=now,
                    expires_at=now.add(seconds=self._challenge_lifetime_seconds),
                ),
                max_active=self._max_active_challenges,
            )
            result = IssuedPlayerChallenge(
                id=challenge.id,
                device_code=device_code,
                user_code=user_code,
                expires_at=challenge.expires_at,
                polling_interval_seconds=POLLING_INTERVAL_SECONDS,
            )
            await uow.commit()
            return result

    async def _challenge_for_exchange(
        self, uow: MinecraftAuthorizationUnitOfWork, device_code: str
    ) -> PlayerAuthorizationChallenge:
        if not device_code:
            raise InvalidChallengeError
        challenge = await uow.minecraft_authorization.get_challenge_by_device_code_hash(
            self._codec.digest(SecretPurpose.DEVICE_CODE, device_code)
        )
        if challenge is None:
            raise InvalidChallengeError
        now = self._clock()
        if challenge.revoked_at is not None:
            raise InvalidChallengeError
        if challenge.is_expired_at(now):
            raise ChallengeExpiredError
        if challenge.exchanged_at is not None:
            raise ChallengeAlreadyExchangedError
        if challenge.approved_by_account_id is None:
            raise AuthorizationPendingError
        return challenge

    async def _exchange(
        self,
        uow: MinecraftAuthorizationUnitOfWork,
        challenge: PlayerAuthorizationChallenge,
        device_code: str,
    ) -> IssuedPlayerGrant:
        account_id = challenge.approved_by_account_id
        if account_id is None:
            raise AuthorizationPendingError
        now = self._clock()
        secret = self._codec.random_secret()
        grant = await uow.minecraft_authorization.exchange_challenge(
            challenge_id=challenge.id,
            device_code_hash=self._codec.digest(SecretPurpose.DEVICE_CODE, device_code),
            expected_origin=challenge.origin,
            expected_installation_id=challenge.installation_id,
            expected_installation_credential_version=challenge.installation_credential_version,
            grant=PlayerGrant(
                id=self._new_uuid(),
                challenge_id=challenge.id,
                token_hash=self._codec.digest(SecretPurpose.PLAYER_TOKEN, secret),
                account_id=account_id,
                java_uuid=challenge.java_uuid,
                origin=challenge.origin,
                installation_id=challenge.installation_id,
                installation_credential_version=challenge.installation_credential_version,
                issued_at=now,
                expires_at=now.add(seconds=self._grant_lifetime_seconds),
            ),
            exchanged_at=now,
        )
        return IssuedPlayerGrant(grant=grant, token=self._codec.player_token(grant.id, secret))

    async def _authenticate(
        self, uow: MinecraftAuthorizationUnitOfWork, token: str
    ) -> tuple[MinecraftPlayerContext, PlayerGrant]:
        """Check the token, grant lifetime, and continued Java ownership.

        Unlinking the Java identity invalidates existing grants even before they expire.
        Transport-specific checks run in the public authentication methods.
        """
        parsed = self._codec.parse_player_token(token)
        if parsed is None:
            raise InvalidPlayerTokenError
        grant_id, secret = parsed
        grant = await uow.minecraft_authorization.get_grant(grant_id)
        now = self._clock()
        if (
            grant is None
            or not grant.is_active_at(now)
            or not hmac.compare_digest(grant.token_hash, self._codec.digest(SecretPurpose.PLAYER_TOKEN, secret))
        ):
            raise InvalidPlayerTokenError
        if await uow.accounts.verified_java_identity(account_id=grant.account_id, java_uuid=grant.java_uuid) is None:
            raise InvalidPlayerTokenError
        return (
            MinecraftPlayerContext(
                grant_id=grant.id,
                account_id=grant.account_id,
                java_uuid=grant.java_uuid,
                origin=grant.origin,
                installation_id=grant.installation_id,
            ),
            grant,
        )

    async def _approvable_challenge(
        self, uow: MinecraftAuthorizationUnitOfWork, user_code: str
    ) -> PlayerAuthorizationChallenge:
        """Return the live, unexchanged challenge a user code names; an approved one may be approved again."""
        normalized_code = self._codec.normalize_user_code(user_code)
        if not normalized_code:
            raise InvalidChallengeError
        challenge = await uow.minecraft_authorization.get_challenge_by_user_code_hash(
            self._codec.digest(SecretPurpose.USER_CODE, normalized_code)
        )
        if challenge is None or challenge.revoked_at is not None or challenge.exchanged_at is not None:
            raise InvalidChallengeError
        if challenge.is_expired_at(self._clock()):
            raise ChallengeExpiredError
        return challenge


def _installation_label(label: str) -> str:
    normalized = label.strip()
    if not normalized or len(normalized) > 80:
        msg = tr(t"minecraft-auth-installation-label-length = Installation label must contain 1 to 80 characters.")
        raise ValidationError(msg)
    return normalized
