"""Authorize Minecraft clients to act for a player's linked account.

A Paper installation credential identifies a server, not a player. Paper and
Fabric clients both start a player challenge, ask the user to approve its code
in the browser, then exchange it for a player grant. Paper ties this exchange
to its installation's credential version; Fabric proves possession of a PKCE
verifier retained by the client. Browser routes also manage installations and
revoke grants.
"""

import hashlib
from typing import Annotated
from uuid import UUID

from litestar import Request, Router, delete, get, post, put
from litestar import status_codes as status
from litestar.di import NamedDependency, Provide
from litestar.params import FromPath, FromQuery, HeaderParameter, JSONBody, QueryParameter, SkipValidation
from pydantic import AnyHttpUrl

from squid.api.contract import ANONYMOUS, PAPER, WEB, WEB_WRITE, browser_only, contract, transport_only
from squid.api.dependencies import (
    MinecraftInstallations,
    MinecraftPlayerAuthorization,
    get_minecraft_installations,
    get_minecraft_player_authorization,
)
from squid.api.errors import responses
from squid.api.idempotency import IdempotencyKey, reserve_idempotent_request, reserve_idempotent_request_for
from squid.api.pagination import CursorParam, OffsetParam, Page, PageSizeParam, resolve_selector
from squid.api.security import BrowserContext, Caller, current_browser_context, prevent_credential_storage
from squid.api.v1.schemas.minecraft_auth import (
    ChallengeApprovalRequest,
    ChallengeApprovalResponse,
    ChallengeCreateResponse,
    ChallengePreviewResponse,
    FabricChallengeCreateRequest,
    FabricChallengeExchangeRequest,
    InstallationCreateRequest,
    InstallationResponse,
    IssuedInstallationResponse,
    IssuedPlayerGrantResponse,
    PaperChallengeCreateRequest,
    PaperChallengeExchangeRequest,
    PlayerGrantResponse,
    ServerProfileSchema,
    UserCode,
)
from squid.core.actors import ActingContext, ServiceActor
from squid.core.errors import NotFoundError, ServiceUnavailableError
from squid.core.minecraft_auth.application.crypto import (
    MAX_INSTALLATION_ID_CHARS,
    MAX_INSTALLATION_SECRET_CHARS,
    MIN_INSTALLATION_ID_CHARS,
    MIN_INSTALLATION_SECRET_CHARS,
)
from squid.core.minecraft_auth.domain import (
    AuthenticatedPaperInstallation,
)
from squid.core.pagination import ChronologicalSort


async def get_minecraft_verification_uri(request: Request) -> AnyHttpUrl:
    """Return the explicitly configured public page that accepts a user code."""
    config = getattr(request.app.state, "config", None)
    minecraft_auth = getattr(config, "minecraft_auth", None)
    verification_uri = getattr(minecraft_auth, "verification_uri", None)
    if not isinstance(verification_uri, AnyHttpUrl):
        raise ServiceUnavailableError(resource="minecraft_auth")
    return verification_uri


InstallationIdHeader = Annotated[
    str | None,
    HeaderParameter(
        name="Squid-Installation-ID",
        schema_extra={"minLength": MIN_INSTALLATION_ID_CHARS, "maxLength": MAX_INSTALLATION_ID_CHARS},
    ),
]
InstallationSecretHeader = Annotated[
    str | None,
    HeaderParameter(
        name="Squid-Installation-Secret",
        schema_extra={"minLength": MIN_INSTALLATION_SECRET_CHARS, "maxLength": MAX_INSTALLATION_SECRET_CHARS},
    ),
]
VerificationUri = NamedDependency[SkipValidation[AnyHttpUrl]]


async def authenticated_paper_installation(
    installations: MinecraftInstallations,
    installation_id: InstallationIdHeader = None,
    installation_secret: InstallationSecretHeader = None,
) -> AuthenticatedPaperInstallation:
    """Authenticate both Paper headers without treating the installation as a player."""
    return await installations.authenticate_headers(installation_id, installation_secret)


AuthenticatedPaper = NamedDependency[SkipValidation[AuthenticatedPaperInstallation]]


async def enforce_paper_request_idempotency(
    caller: NamedDependency[SkipValidation[Caller]],
    request: Request,
    installation: AuthenticatedPaper,
    idempotency_key: IdempotencyKey = None,
) -> None:
    """Scope Paper retries to the installation and its current credential version.

    Rotating the credential starts a new namespace, so a key used with the old
    credential cannot replay its response under the replacement credential.
    """
    namespace = f"minecraft-installation:{installation.id}:{installation.credential_version}"
    installation_actor = ServiceActor(service_id=f"minecraft-installation:{installation.id}", credential_id=namespace)
    installation_context = ActingContext(
        installation_actor, installation_actor, invocation_id=caller.context().invocation_id
    )
    installation_caller = Caller(kind="service", subject=namespace, acting_context=installation_context)
    await reserve_idempotent_request_for(request, installation_caller, idempotency_key, namespace=namespace)


async def enforce_fabric_request_idempotency(
    caller: NamedDependency[SkipValidation[Caller]],
    request: Request,
    idempotency_key: IdempotencyKey = None,
) -> None:
    """Scope anonymous Fabric retries to a digest of the client's observed IP address."""
    peer = request.client.host if request.client is not None else "unknown"
    peer_digest = hashlib.sha256(peer.encode()).hexdigest()
    await reserve_idempotent_request_for(request, caller, idempotency_key, namespace=f"minecraft-fabric:{peer_digest}")


@post(
    "/paper/installations",
    status_code=status.HTTP_201_CREATED,
    responses=responses(400, 401, 403, 422, 503),
    operation_id="paper_installation_create",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    dependencies={
        "context": Provide(current_browser_context),
        "_reservation": Provide(reserve_idempotent_request),
        "installation": Provide(authenticated_paper_installation),
        "verification_uri": Provide(get_minecraft_verification_uri),
    },
)
async def create_installation(
    data: JSONBody[InstallationCreateRequest],
    installations: MinecraftInstallations,
    context: BrowserContext,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> IssuedInstallationResponse:
    """Register a Paper server and return its new plaintext secret.

    Retrying with the same Idempotency-Key can replay this response. Installation
    listings omit the secret; rotate the credential if it is lost.
    """
    issued = await installations.register(label=data.label, profile=data.profile.to_domain(), context=context)
    return IssuedInstallationResponse.from_domain(issued)


@get(
    "/paper/installations",
    responses=responses(400, 401, 403, 503),
    operation_id="paper_installations_list",
    security=[WEB],
    opt=contract(cli=browser_only()),
    status_code=200,
    dependencies={
        "context": Provide(current_browser_context),
        "installation": Provide(authenticated_paper_installation),
        "verification_uri": Provide(get_minecraft_verification_uri),
    },
)
async def list_installations(
    installations: MinecraftInstallations,
    context: BrowserContext,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.OLDEST,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
    page_size: PageSizeParam = 50,
) -> Page[InstallationResponse]:
    """List only the signed-in account's Paper installations, without secrets or digests."""
    owned = await installations.list_owned(context=context)
    page = sort.page(
        owned,
        selector=resolve_selector(offset=offset, cursor=cursor),
        page_size=page_size,
        identifier=lambda row: row.id,
        created_at=lambda row: row.created_at,
        id_type=UUID,
    )
    return Page.from_domain(page, InstallationResponse.from_domain)


@post(
    "/paper/installations/{installation_id:uuid}/rotate",
    responses=responses(400, 401, 403, 404, 422, 503),
    operation_id="paper_installation_rotate",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
    dependencies={
        "context": Provide(current_browser_context),
        "_reservation": Provide(reserve_idempotent_request),
        "installation": Provide(authenticated_paper_installation),
        "verification_uri": Provide(get_minecraft_verification_uri),
    },
)
async def rotate_installation(
    installation_id: FromPath[UUID],
    installations: MinecraftInstallations,
    context: BrowserContext,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> IssuedInstallationResponse:
    """Revoke an owned installation's old credential and return its replacement secret."""
    issued = await installations.rotate(installation_id=installation_id, context=context)
    return IssuedInstallationResponse.from_domain(issued)


@put(
    "/paper/installations/{installation_id:uuid}/profile",
    responses=responses(400, 401, 403, 404, 422, 503),
    operation_id="paper_installation_profile_update",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
    dependencies={
        "context": Provide(current_browser_context),
        "_reservation": Provide(reserve_idempotent_request),
        "installation": Provide(authenticated_paper_installation),
        "verification_uri": Provide(get_minecraft_verification_uri),
    },
)
async def update_installation_profile(
    installation_id: FromPath[UUID],
    data: JSONBody[ServerProfileSchema],
    installations: MinecraftInstallations,
    context: BrowserContext,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> InstallationResponse:
    """Replace an owned server's explicit public-listing and sponsorship preferences."""
    installation = await installations.update_profile(
        installation_id=installation_id, profile=data.to_domain(), context=context
    )
    return InstallationResponse.from_domain(installation)


@delete(
    "/paper/installations/{installation_id:uuid}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(400, 401, 403, 404, 422, 503),
    operation_id="paper_installation_revoke",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    dependencies={
        "context": Provide(current_browser_context),
        "_reservation": Provide(reserve_idempotent_request),
        "installation": Provide(authenticated_paper_installation),
        "verification_uri": Provide(get_minecraft_verification_uri),
    },
)
async def revoke_installation(
    installation_id: FromPath[UUID],
    installations: MinecraftInstallations,
    context: BrowserContext,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> None:
    """Revoke an owned server and all pending or active authorization derived from it."""
    await installations.revoke(installation_id=installation_id, context=context)


@post(
    "/paper/challenges",
    status_code=status.HTTP_201_CREATED,
    responses=responses(400, 401, 409, 422, 429, 503),
    operation_id="paper_challenge_start",
    security=[PAPER],
    opt=contract(cli=transport_only()),
    dependencies={
        "context": Provide(current_browser_context),
        "_reservation": Provide(enforce_paper_request_idempotency),
        "installation": Provide(authenticated_paper_installation),
        "verification_uri": Provide(get_minecraft_verification_uri),
    },
)
async def start_paper_challenge(
    data: JSONBody[PaperChallengeCreateRequest],
    players: MinecraftPlayerAuthorization,
    installation: AuthenticatedPaper,
    verification_uri: VerificationUri,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> ChallengeCreateResponse:
    """Start player authorization bound to the authenticated Paper credential version."""
    challenge = await players.start_paper_challenge(installation=installation, java_uuid=data.java_uuid)
    return ChallengeCreateResponse.from_domain(challenge, verification_uri=verification_uri)


@post(
    "/paper/challenges/exchange",
    responses=responses(400, 401, 409, 422, 503),
    operation_id="paper_challenge_exchange",
    security=[PAPER],
    opt=contract(cli=transport_only()),
    status_code=200,
    dependencies={
        "context": Provide(current_browser_context),
        "_reservation": Provide(enforce_paper_request_idempotency),
        "installation": Provide(authenticated_paper_installation),
        "verification_uri": Provide(get_minecraft_verification_uri),
    },
)
async def exchange_paper_challenge(
    data: JSONBody[PaperChallengeExchangeRequest],
    players: MinecraftPlayerAuthorization,
    installation: AuthenticatedPaper,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> IssuedPlayerGrantResponse:
    """Exchange one approved Paper challenge on the same authenticated installation."""
    issued = await players.exchange_paper(device_code=data.device_code, installation=installation)
    return IssuedPlayerGrantResponse.from_domain(issued)


@post(
    "/fabric/challenges",
    status_code=status.HTTP_201_CREATED,
    responses=responses(400, 409, 422, 429, 503),
    operation_id="fabric_challenge_start",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
    dependencies={
        "context": Provide(current_browser_context),
        "_reservation": Provide(enforce_fabric_request_idempotency),
        "verification_uri": Provide(get_minecraft_verification_uri),
        "installation": Provide(authenticated_paper_installation),
    },
)
async def start_fabric_challenge(
    data: JSONBody[FabricChallengeCreateRequest],
    players: MinecraftPlayerAuthorization,
    verification_uri: VerificationUri,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> ChallengeCreateResponse:
    """Start Fabric authorization using the client's S256 PKCE challenge.

    The client keeps its verifier and supplies it when exchanging the approved
    challenge for a player grant.
    """
    challenge = await players.start_fabric_challenge(
        java_uuid=data.java_uuid, pkce_s256_challenge=data.pkce_s256_challenge
    )
    return ChallengeCreateResponse.from_domain(challenge, verification_uri=verification_uri)


@post(
    "/fabric/challenges/exchange",
    responses=responses(400, 409, 422, 503),
    operation_id="fabric_challenge_exchange",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
    status_code=200,
    dependencies={
        "context": Provide(current_browser_context),
        "_reservation": Provide(enforce_fabric_request_idempotency),
        "installation": Provide(authenticated_paper_installation),
        "verification_uri": Provide(get_minecraft_verification_uri),
    },
)
async def exchange_fabric_challenge(
    data: JSONBody[FabricChallengeExchangeRequest],
    players: MinecraftPlayerAuthorization,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> IssuedPlayerGrantResponse:
    """Exchange one approved Fabric challenge by proving its client-held PKCE verifier."""
    issued = await players.exchange_fabric(device_code=data.device_code, pkce_verifier=data.pkce_verifier)
    return IssuedPlayerGrantResponse.from_domain(issued)


@get(
    "/challenges/approval",
    responses=responses(400, 401, 403, 409, 422, 503),
    operation_id="minecraft_challenge_preview",
    security=[WEB],
    opt=contract(cli=browser_only()),
    status_code=200,
    dependencies={
        "context": Provide(current_browser_context),
        "installation": Provide(authenticated_paper_installation),
        "verification_uri": Provide(get_minecraft_verification_uri),
    },
)
async def preview_challenge(
    players: MinecraftPlayerAuthorization,
    context: BrowserContext,
    user_code: Annotated[UserCode, QueryParameter()],
) -> ChallengePreviewResponse:
    """Show the player, origin and server a code would authorize, and whether the caller owns the player."""
    return ChallengePreviewResponse.from_domain(await players.preview(user_code=user_code, context=context))


@post(
    "/challenges/approval",
    responses=responses(400, 401, 403, 409, 422, 503),
    operation_id="minecraft_challenge_approve",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
    dependencies={
        "context": Provide(current_browser_context),
        "_reservation": Provide(reserve_idempotent_request),
        "installation": Provide(authenticated_paper_installation),
        "verification_uri": Provide(get_minecraft_verification_uri),
    },
)
async def approve_challenge(
    data: JSONBody[ChallengeApprovalRequest],
    players: MinecraftPlayerAuthorization,
    context: BrowserContext,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> ChallengeApprovalResponse:
    """Approve only the Java UUID authoritatively attached to the signed-in account."""
    challenge = await players.approve(user_code=data.user_code, context=context)
    return ChallengeApprovalResponse.from_domain(challenge)


@get(
    "/grants",
    responses=responses(400, 401, 403, 503),
    operation_id="minecraft_grants_list",
    security=[WEB],
    opt=contract(cli=browser_only()),
    status_code=200,
    dependencies={
        "context": Provide(current_browser_context),
        "installation": Provide(authenticated_paper_installation),
        "verification_uri": Provide(get_minecraft_verification_uri),
    },
)
async def list_grants(
    players: MinecraftPlayerAuthorization,
    context: BrowserContext,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.OLDEST,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
    page_size: PageSizeParam = 50,
) -> Page[PlayerGrantResponse]:
    """List the signed-in account's active Minecraft player grants."""
    owned = await players.list_active_grants(context=context)
    page = sort.page(
        owned,
        selector=resolve_selector(offset=offset, cursor=cursor),
        page_size=page_size,
        identifier=lambda row: row.id,
        created_at=lambda row: row.issued_at,
        id_type=UUID,
    )
    return Page.from_domain(page, PlayerGrantResponse.from_domain)


@delete(
    "/grants/{grant_id:uuid}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(400, 401, 403, 404, 422, 503),
    operation_id="minecraft_grant_revoke",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    dependencies={
        "context": Provide(current_browser_context),
        "_reservation": Provide(reserve_idempotent_request),
        "installation": Provide(authenticated_paper_installation),
        "verification_uri": Provide(get_minecraft_verification_uri),
    },
)
async def revoke_grant(
    grant_id: FromPath[UUID],
    players: MinecraftPlayerAuthorization,
    context: BrowserContext,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> None:
    """Revoke one grant only when it belongs to the signed-in account."""
    revoked = await players.revoke_grant(grant_id=grant_id, context=context)
    if not revoked:
        raise NotFoundError


router = Router(
    opt={"x-squid-private-response": True},
    dependencies={
        "installations": Provide(get_minecraft_installations, sync_to_thread=False),
        "players": Provide(get_minecraft_player_authorization, sync_to_thread=False),
    },
    path="/minecraft/auth",
    tags=["minecraft-authentication"],
    route_handlers=[
        create_installation,
        list_installations,
        rotate_installation,
        update_installation_profile,
        revoke_installation,
        start_paper_challenge,
        exchange_paper_challenge,
        start_fabric_challenge,
        exchange_fabric_challenge,
        preview_challenge,
        approve_challenge,
        list_grants,
        revoke_grant,
    ],
    after_request=prevent_credential_storage,
)
