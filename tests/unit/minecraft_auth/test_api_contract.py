"""Minecraft authorization HTTP payloads and dependency arguments using scripted services."""

from dataclasses import dataclass, replace
from typing import override
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from litestar import Litestar
from pydantic import AnyHttpUrl
from pydantic import ValidationError as PydanticValidationError
from whenever import Instant

from squid.api.app import create_api_app
from squid.api.dependencies import get_minecraft_installations, get_minecraft_player_authorization
from squid.api.openapi import openapi_document
from squid.api.security import ANONYMOUS, Caller, current_browser_account_id, current_caller
from squid.api.v1.minecraft_auth import router
from squid.api.v1.schemas.minecraft_auth import (
    ChallengeApprovalRequest,
    FabricChallengeCreateRequest,
    InstallationCreateRequest,
    PaperChallengeCreateRequest,
)
from squid.core.actors import ActingContext
from squid.core.errors import AuthenticationError
from squid.core.idempotency import IdempotencyService, PendingRequest
from squid.core.minecraft_auth.application import InstallationCredentialService, PlayerAuthorizationService
from squid.core.minecraft_auth.domain import (
    AuthenticatedPaperInstallation,
    IssuedInstallationCredential,
    IssuedPlayerChallenge,
    IssuedPlayerGrant,
    MinecraftClientOrigin,
    PlayerChallengePreview,
    PlayerGrantSummary,
    PublicServerProfile,
)
from squid.core.minecraft_auth.errors import AuthorizationPendingError, InvalidInstallationCredentialError
from squid.core.minecraft_auth.models import PaperInstallation, PlayerAuthorizationChallenge, PlayerGrant
from tests.support.litestar import DependencyOverrides, asgi_transport, route_app
from tests.unit.api.fakes import TEST_CONFIG

pytestmark = pytest.mark.asyncio

ACCOUNT_ID = 42
JAVA_UUID = UUID("d8de679a-3de4-4cb9-9f11-c961c72a3531")
INSTALLATION_ID = UUID("a2b0b451-1591-42e0-ad75-165b43409eaf")
CHALLENGE_ID = UUID("3236a702-9171-4d7e-961c-f34707691cef")
GRANT_ID = UUID("139533d8-3172-4b0f-bb86-c76603cd75af")
NOW = Instant.parse_iso("2026-08-11T12:00:00Z")
INSTALLATION_SECRET = "s" * 43
ROTATED_SECRET = "r" * 43
DEVICE_CODE = "d" * 43
USER_CODE = "ABCD-EFGH-IJKL-MNOP"
PKCE_CHALLENGE = "A" * 43
PKCE_VERIFIER = "v" * 43
VERIFICATION_URI = AnyHttpUrl("https://catalogue.test/minecraft/link")


def installation(*, profile: PublicServerProfile | None = None, credential_version: int = 1) -> PaperInstallation:
    return PaperInstallation(
        id=INSTALLATION_ID,
        owner_account_id=ACCOUNT_ID,
        label="Test server",
        secret_hash=b"h" * 32,
        credential_version=credential_version,
        profile=profile or PublicServerProfile(),
        created_at=NOW,
    )


def challenge(*, origin: MinecraftClientOrigin) -> IssuedPlayerChallenge:
    return IssuedPlayerChallenge(
        id=CHALLENGE_ID,
        device_code=DEVICE_CODE,
        user_code=USER_CODE,
        expires_at=NOW.add(minutes=10),
        polling_interval_seconds=3,
    )


def grant(*, origin: MinecraftClientOrigin, installation_id: UUID | None = None) -> IssuedPlayerGrant:
    stored = PlayerGrant(
        id=GRANT_ID,
        challenge_id=CHALLENGE_ID,
        token_hash=b"t" * 32,
        account_id=ACCOUNT_ID,
        java_uuid=JAVA_UUID,
        origin=origin,
        installation_id=installation_id,
        installation_credential_version=1 if installation_id is not None else None,
        issued_at=NOW,
        expires_at=NOW.add(minutes=5),
    )
    return IssuedPlayerGrant(grant=stored, token=f"sqpt_{GRANT_ID.hex}_{'p' * 43}")


class FakeInstallations(InstallationCredentialService):
    """Record owner IDs and update one fixture installation without checking ownership.

    Header authentication accepts the original fixture secret even after rotation; these
    tests check route translation, while service tests cover credential invalidation.
    """

    def __init__(self) -> None:
        self.current = installation()
        self.authenticated_token: str | None = None
        self.owner_ids: list[int] = []

    @override
    async def register(
        self, *, context: ActingContext, label: str, profile: PublicServerProfile | None = None
    ) -> IssuedInstallationCredential:
        owner_account_id = context.effective.require_account_id()
        self.owner_ids.append(owner_account_id)
        self.current = replace(self.current, label=label.strip(), profile=profile or PublicServerProfile())
        return IssuedInstallationCredential(
            self.current,
            f"sqpi_{self.current.id.hex}_{INSTALLATION_SECRET}",
        )

    @override
    async def list_owned(self, *, context: ActingContext) -> tuple[PaperInstallation, ...]:
        owner_account_id = context.effective.require_account_id()
        self.owner_ids.append(owner_account_id)
        return (self.current,)

    @override
    async def rotate(self, *, context: ActingContext, installation_id: UUID) -> IssuedInstallationCredential:
        owner_account_id = context.effective.require_account_id()
        assert installation_id == self.current.id
        self.owner_ids.append(owner_account_id)
        self.current = replace(self.current, credential_version=2, rotated_at=NOW)
        return IssuedInstallationCredential(self.current, f"sqpi_{self.current.id.hex}_{ROTATED_SECRET}")

    @override
    async def revoke(self, *, context: ActingContext, installation_id: UUID) -> PaperInstallation:
        owner_account_id = context.effective.require_account_id()
        assert installation_id == self.current.id
        self.owner_ids.append(owner_account_id)
        self.current = replace(self.current, revoked_at=NOW)
        return self.current

    @override
    async def update_profile(
        self, *, context: ActingContext, installation_id: UUID, profile: PublicServerProfile
    ) -> PaperInstallation:
        owner_account_id = context.effective.require_account_id()
        assert installation_id == self.current.id
        self.owner_ids.append(owner_account_id)
        self.current = replace(self.current, profile=profile)
        return self.current

    @override
    async def authenticate(self, token: str) -> AuthenticatedPaperInstallation:
        self.authenticated_token = token
        return AuthenticatedPaperInstallation(
            id=self.current.id,
            owner_account_id=self.current.owner_account_id,
            credential_version=self.current.credential_version,
        )

    @override
    async def authenticate_headers(
        self,
        installation_id: str | None,
        installation_secret: str | None,
    ) -> AuthenticatedPaperInstallation:
        if installation_id is None or installation_secret is None or not 32 <= len(installation_secret) <= 512:
            raise InvalidInstallationCredentialError
        try:
            parsed_id = UUID(installation_id)
        except ValueError:
            raise InvalidInstallationCredentialError from None
        if parsed_id != self.current.id or installation_secret != INSTALLATION_SECRET:
            raise InvalidInstallationCredentialError
        return await self.authenticate(f"sqpi_{parsed_id.hex}_{installation_secret}")


class FakePlayers(PlayerAuthorizationService):
    """Record route arguments and return fixed challenges or grants without tracking exchanges."""

    def __init__(self) -> None:
        self.paper_installation: AuthenticatedPaperInstallation | None = None
        self.fabric_proof: tuple[UUID, str] | None = None
        self.approved_as: int | None = None
        self.revoked_as: tuple[UUID, int] | None = None
        self.fabric_error: Exception | None = None

    @override
    async def start_paper_challenge(
        self,
        *,
        installation: AuthenticatedPaperInstallation,
        java_uuid: UUID,
    ) -> IssuedPlayerChallenge:
        assert java_uuid == JAVA_UUID
        self.paper_installation = installation
        return challenge(origin=MinecraftClientOrigin.PAPER)

    @override
    async def start_fabric_challenge(
        self,
        *,
        java_uuid: UUID,
        pkce_s256_challenge: str,
    ) -> IssuedPlayerChallenge:
        self.fabric_proof = (java_uuid, pkce_s256_challenge)
        return challenge(origin=MinecraftClientOrigin.FABRIC)

    @override
    async def preview(self, *, context: ActingContext, user_code: str) -> PlayerChallengePreview:
        assert user_code == USER_CODE
        return PlayerChallengePreview(
            java_uuid=JAVA_UUID,
            player_name="Player",
            owned=context.effective.require_account_id() == ACCOUNT_ID,
            origin=MinecraftClientOrigin.PAPER,
            server_label="Server",
            expires_at=NOW.add(minutes=10),
            approved_at=None,
        )

    @override
    async def approve(self, *, context: ActingContext, user_code: str) -> PlayerAuthorizationChallenge:
        account_id = context.effective.require_account_id()
        assert user_code == USER_CODE
        self.approved_as = account_id
        return PlayerAuthorizationChallenge(
            id=CHALLENGE_ID,
            device_code_hash=b"d" * 32,
            user_code_hash=b"u" * 32,
            origin=MinecraftClientOrigin.FABRIC,
            java_uuid=JAVA_UUID,
            created_at=NOW,
            expires_at=NOW.add(minutes=10),
            pkce_s256_challenge=PKCE_CHALLENGE,
            approved_by_account_id=account_id,
            approved_at=NOW,
        )

    @override
    async def exchange_paper(
        self,
        *,
        device_code: str,
        installation: AuthenticatedPaperInstallation,
    ) -> IssuedPlayerGrant:
        assert device_code == DEVICE_CODE
        self.paper_installation = installation
        return grant(origin=MinecraftClientOrigin.PAPER, installation_id=installation.id)

    @override
    async def exchange_fabric(self, *, device_code: str, pkce_verifier: str) -> IssuedPlayerGrant:
        if self.fabric_error is not None:
            raise self.fabric_error
        assert (device_code, pkce_verifier) == (DEVICE_CODE, PKCE_VERIFIER)
        return grant(origin=MinecraftClientOrigin.FABRIC)

    @override
    async def list_active_grants(self, *, context: ActingContext) -> tuple[PlayerGrantSummary, ...]:
        assert context.effective.require_account_id() == ACCOUNT_ID
        return (PlayerGrantSummary(GRANT_ID, MinecraftClientOrigin.FABRIC, None, NOW, NOW.add(hours=1)),)

    @override
    async def revoke_grant(self, *, context: ActingContext, grant_id: UUID) -> bool:
        account_id = context.effective.require_account_id()
        self.revoked_as = (grant_id, account_id)
        return True


class RecordingIdempotency:
    """Record reservation inputs and treat every call as new; replay behavior is not modeled."""

    def __init__(self) -> None:
        self.reservations: list[dict[str, object]] = []

    async def reserve(self, **values: object) -> PendingRequest:
        self.reservations.append(values)
        return PendingRequest(uuid4())


def app_with_fakes(
    installations: FakeInstallations,
    players: FakePlayers,
    *,
    signed_in: bool = True,
    idempotency: RecordingIdempotency | None = None,
) -> Litestar:

    @dataclass(frozen=True, slots=True)
    class Services:
        idempotency: IdempotencyService | RecordingIdempotency | None

    @dataclass(frozen=True, slots=True)
    class Runtime:
        services: Services

    overrides: DependencyOverrides = {}

    async def installation_dependency() -> FakeInstallations:
        return installations

    async def player_dependency() -> FakePlayers:
        return players

    async def account_dependency() -> int:
        if not signed_in:
            raise AuthenticationError
        return ACCOUNT_ID

    async def caller_dependency() -> Caller:
        return Caller(kind="account", subject=f"account:{ACCOUNT_ID}", account_id=ACCOUNT_ID)

    overrides[get_minecraft_installations] = installation_dependency
    overrides[get_minecraft_player_authorization] = player_dependency
    overrides[current_browser_account_id] = account_dependency
    overrides[current_caller] = caller_dependency
    app = route_app([router], overrides=overrides, handle_errors=True)
    app.state.runtime = Runtime(Services(idempotency))
    app.state.config = TEST_CONFIG.model_copy(
        update={"minecraft_auth": TEST_CONFIG.minecraft_auth.model_copy(update={"verification_uri": VERIFICATION_URI})}
    )
    return app


async def test_request_schemas_forbid_client_authority_and_unknown_fields() -> None:
    with pytest.raises(PydanticValidationError):
        InstallationCreateRequest.model_validate({"label": "Server", "account_id": ACCOUNT_ID})
    with pytest.raises(PydanticValidationError):
        PaperChallengeCreateRequest.model_validate({"java_uuid": str(JAVA_UUID), "origin": "paper"})
    with pytest.raises(PydanticValidationError):
        FabricChallengeCreateRequest.model_validate(
            {
                "java_uuid": str(JAVA_UUID),
                "pkce_s256_challenge": PKCE_CHALLENGE,
                "origin": "fabric",
            }
        )
    with pytest.raises(PydanticValidationError):
        ChallengeApprovalRequest.model_validate({"user_code": USER_CODE, "account_id": ACCOUNT_ID})


async def test_openapi_declares_paper_headers_and_server_scoped_idempotency() -> None:
    contract = openapi_document(create_api_app())
    paths = {path.removeprefix("/v1"): item for path, item in contract["paths"].items()}
    paper_start = paths["/minecraft/auth/paper/challenges"]["post"]
    headers = {parameter["name"]: parameter for parameter in paper_start["parameters"] if parameter["in"] == "header"}
    header_names = headers.keys()

    assert {"Squid-Installation-ID", "Squid-Installation-Secret"} <= header_names
    assert headers["Squid-Installation-ID"]["schema"] == {
        "oneOf": [{"type": "string"}, {"type": "null"}],
        "minLength": 32,
        "maxLength": 45,
    }
    assert headers["Squid-Installation-Secret"]["schema"] == {
        "oneOf": [{"type": "string"}, {"type": "null"}],
        "minLength": 32,
        "maxLength": 512,
    }
    assert "Idempotency-Key" in header_names
    mutations = (
        ("/minecraft/auth/paper/installations", "post"),
        ("/minecraft/auth/paper/installations/{installation_id}/rotate", "post"),
        ("/minecraft/auth/paper/installations/{installation_id}/profile", "put"),
        ("/minecraft/auth/paper/installations/{installation_id}", "delete"),
        ("/minecraft/auth/paper/challenges", "post"),
        ("/minecraft/auth/paper/challenges/exchange", "post"),
        ("/minecraft/auth/fabric/challenges", "post"),
        ("/minecraft/auth/fabric/challenges/exchange", "post"),
        ("/minecraft/auth/challenges/approval", "post"),
        ("/minecraft/auth/grants/{grant_id}", "delete"),
    )
    for path, method in mutations:
        operation = paths[path][method]
        assert any(
            parameter["in"] == "header" and parameter["name"] == "Idempotency-Key"
            for parameter in operation.get("parameters", [])
        ), f"{method.upper()} {path} lacks Idempotency-Key"


async def test_routes_derive_account_origin_and_paper_installation_from_dependencies() -> None:
    installations = FakeInstallations()
    players = FakePlayers()
    app = app_with_fakes(installations, players)
    paper_headers = {
        "Squid-Installation-ID": str(INSTALLATION_ID),
        "Squid-Installation-Secret": INSTALLATION_SECRET,
    }

    async with AsyncClient(transport=asgi_transport(app), base_url="http://test") as client:
        created = await client.post(
            "/minecraft/auth/paper/installations",
            json={
                "label": " Test server ",
                "profile": {"enabled": True, "display_name": "Community", "sponsor_opt_in": True},
            },
        )
        listed = await client.get("/minecraft/auth/paper/installations")
        profiled = await client.put(
            f"/minecraft/auth/paper/installations/{INSTALLATION_ID}/profile",
            json={"enabled": True, "display_name": "Updated", "sponsor_opt_in": True},
        )
        rotated = await client.post(f"/minecraft/auth/paper/installations/{INSTALLATION_ID}/rotate")
        paper_started = await client.post(
            "/minecraft/auth/paper/challenges",
            headers=paper_headers,
            json={"java_uuid": str(JAVA_UUID)},
        )
        paper_exchanged = await client.post(
            "/minecraft/auth/paper/challenges/exchange",
            headers=paper_headers,
            json={"device_code": DEVICE_CODE},
        )
        fabric_started = await client.post(
            "/minecraft/auth/fabric/challenges",
            json={"java_uuid": str(JAVA_UUID), "pkce_s256_challenge": PKCE_CHALLENGE},
        )
        fabric_exchanged = await client.post(
            "/minecraft/auth/fabric/challenges/exchange",
            json={"device_code": DEVICE_CODE, "pkce_verifier": PKCE_VERIFIER},
        )
        previewed = await client.get("/minecraft/auth/challenges/approval", params={"user_code": USER_CODE})
        approved = await client.post(
            "/minecraft/auth/challenges/approval",
            json={"user_code": USER_CODE},
        )
        grants = await client.get("/minecraft/auth/grants")
        grant_revoked = await client.delete(f"/minecraft/auth/grants/{GRANT_ID}")
        installation_revoked = await client.delete(f"/minecraft/auth/paper/installations/{INSTALLATION_ID}")

    assert grants.json()["items"] == [
        {"id": str(GRANT_ID), "origin": "fabric", "server_label": None, "expires_at": "2026-08-11T13:00:00Z"}
    ]
    assert created.status_code == 201
    assert created.json()["secret"] == INSTALLATION_SECRET
    assert "secret_hash" not in created.text
    assert listed.json()["items"][0].keys().isdisjoint({"secret", "secret_hash", "owner_account_id"})
    assert profiled.json()["profile"]["display_name"] == "Updated"
    assert rotated.json()["secret"] == ROTATED_SECRET
    assert paper_started.status_code == 201
    assert paper_started.json()["verification_uri"] == str(VERIFICATION_URI)
    assert paper_started.json()["verification_uri_complete"] == f"{VERIFICATION_URI}?code={USER_CODE}"
    assert paper_exchanged.json()["origin"] == "paper"
    assert fabric_started.status_code == 201
    assert fabric_started.json()["verification_uri_complete"] == f"{VERIFICATION_URI}?code={USER_CODE}"
    assert fabric_exchanged.json()["origin"] == "fabric"
    assert previewed.json() == {
        "java_uuid": str(JAVA_UUID),
        "player_name": "Player",
        "owned": True,
        "origin": "paper",
        "server_label": "Server",
        "expires_at": "2026-08-11T12:10:00Z",
        "approved_at": None,
    }
    assert approved.json()["java_uuid"] == str(JAVA_UUID)
    assert grant_revoked.status_code == 204
    assert installation_revoked.status_code == 204
    assert installations.owner_ids == [ACCOUNT_ID] * 5
    assert installations.authenticated_token == f"sqpi_{INSTALLATION_ID.hex}_{INSTALLATION_SECRET}"
    assert players.paper_installation is not None
    assert players.fabric_proof == (JAVA_UUID, PKCE_CHALLENGE)
    assert players.approved_as == ACCOUNT_ID
    assert players.revoked_as == (GRANT_ID, ACCOUNT_ID)
    for response in (
        created,
        listed,
        profiled,
        rotated,
        paper_started,
        paper_exchanged,
        fabric_started,
        fabric_exchanged,
        approved,
        grant_revoked,
        installation_revoked,
    ):
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["Pragma"] == "no-cache"
    for response in (grant_revoked, installation_revoked):
        assert response.content == b""
        assert "content-type" not in response.headers


async def test_one_time_device_responses_use_server_derived_idempotency_namespaces() -> None:
    idempotency = RecordingIdempotency()
    app = app_with_fakes(FakeInstallations(), FakePlayers(), idempotency=idempotency)
    paper_headers = {
        "Squid-Installation-ID": str(INSTALLATION_ID),
        "Squid-Installation-Secret": INSTALLATION_SECRET,
        "Idempotency-Key": "paper-retry-key",
    }

    async with AsyncClient(transport=asgi_transport(app), base_url="http://test") as client:
        paper = await client.post(
            "/minecraft/auth/paper/challenges",
            headers=paper_headers,
            json={"java_uuid": str(JAVA_UUID)},
        )
        fabric = await client.post(
            "/minecraft/auth/fabric/challenges",
            headers={"Idempotency-Key": "fabric-retry-key"},
            json={"java_uuid": str(JAVA_UUID), "pkce_s256_challenge": PKCE_CHALLENGE},
        )

    assert paper.status_code == 201
    assert fabric.status_code == 201
    assert idempotency.reservations[0]["caller"] == f"minecraft-installation:{INSTALLATION_ID}:1"
    fabric_caller = idempotency.reservations[1]["caller"]
    assert isinstance(fabric_caller, str)
    assert fabric_caller.startswith("minecraft-fabric:")
    assert "127.0.0.1" not in fabric_caller


async def test_invalid_paper_installation_headers_are_indistinguishable() -> None:
    app = app_with_fakes(FakeInstallations(), FakePlayers())

    async with AsyncClient(transport=asgi_transport(app), base_url="http://test") as client:
        responses = [
            await client.post(
                "/minecraft/auth/paper/challenges",
                headers=headers,
                json={"java_uuid": str(JAVA_UUID)},
            )
            for headers in (
                {},
                {"Squid-Installation-ID": str(INSTALLATION_ID)},
                {
                    "Squid-Installation-ID": "not-a-uuid",
                    "Squid-Installation-Secret": INSTALLATION_SECRET,
                },
                {
                    "Squid-Installation-ID": str(INSTALLATION_ID),
                    "Squid-Installation-Secret": "short",
                },
                {
                    "Squid-Installation-ID": "22222222-2222-4222-8222-222222222222",
                    "Squid-Installation-Secret": INSTALLATION_SECRET,
                },
                {
                    "Squid-Installation-ID": str(INSTALLATION_ID),
                    "Squid-Installation-Secret": "x" * 43,
                },
                {
                    "Squid-Installation-ID": "x" * 46,
                    "Squid-Installation-Secret": INSTALLATION_SECRET,
                },
                {
                    "Squid-Installation-ID": str(INSTALLATION_ID),
                    "Squid-Installation-Secret": "x" * 513,
                },
            )
        ]

    assert {response.status_code for response in responses} == {401}
    assert len({response.content for response in responses}) == 1
    assert responses[0].json()["context"] == {"minecraft_auth_code": "invalid_installation_credential"}


async def test_authorization_errors_map_to_stable_problem_context_without_secrets() -> None:
    installations = FakeInstallations()
    players = FakePlayers()
    players.fabric_error = AuthorizationPendingError()
    app = app_with_fakes(installations, players)

    async with AsyncClient(transport=asgi_transport(app), base_url="http://test") as client:
        response = await client.post(
            "/minecraft/auth/fabric/challenges/exchange",
            json={"device_code": DEVICE_CODE, "pkce_verifier": PKCE_VERIFIER},
        )

    assert response.status_code == 409
    assert response.json()["context"] == {"minecraft_auth_code": "authorization_pending"}
    assert DEVICE_CODE not in response.text
    assert PKCE_VERIFIER not in response.text


async def test_account_dependency_rejects_services_and_stale_consent() -> None:
    with pytest.raises(AuthenticationError):
        await current_browser_account_id(ANONYMOUS)
    caller = Caller(
        kind="account",
        subject="account:42",
        account_id=ACCOUNT_ID,
    )

    assert await current_browser_account_id(caller) == ACCOUNT_ID
