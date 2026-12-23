"""HTTP credential callers and declarative permission-node checks."""

import hmac
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from litestar import Request, Response
from litestar.connection import ASGIConnection
from litestar.di import NamedDependency
from litestar.handlers import BaseRouteHandler
from litestar.params import SkipValidation
from whenever import Instant

from squid.core.accounts.domain import RecentAccountProof
from squid.core.actors import ActingContext, Actor, AnonymousActor, ServiceActor, UserActor
from squid.core.cli_auth.application import CLI_SESSION_TOKEN_PREFIX
from squid.core.cli_auth.errors import CliAuthorizationError
from squid.core.errors import AuthenticationError, AuthorizationError, DomainError
from squid.core.minecraft_auth.application.crypto import PLAYER_TOKEN_PREFIX
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain import CATALOGUE, Pattern, PermissionNode
from squid.core.permissions.errors import CredentialPermissionDeniedError, PermissionDeniedError

if TYPE_CHECKING:
    from squid.runtime import ApiApplication, ApplicationRuntime


@dataclass(frozen=True, slots=True)
class Caller:
    """Identity and credential permissions used to authorize an HTTP request.

    Browser sessions, CLI sessions, Minecraft grants, and API keys share this
    representation. `nodes` limits the credential; the permission service checks
    the account's authority separately. Both must allow an operation when the
    credential has an owner. Ownerless service credentials use their nodes alone.
    """

    kind: Literal["anonymous", "service", "account", "cli", "minecraft_player"]
    subject: str
    nodes: frozenset[Pattern] = field(default_factory=frozenset)
    """Parsed patterns, so authorization matches rather than re-parses per check."""
    account_id: int | None = None
    """Effective account, or None for anonymous and ownerless service callers.

    Resolve linked provider identities through the account service when needed.
    HTTP permission checks use the account ID and do not use a Discord guild.
    """
    minecraft_origin: Literal["paper", "fabric"] | None = None
    java_uuid: UUID | None = None
    installation_id: UUID | None = None
    grant_id: UUID | None = None
    cli_device_id: UUID | None = None
    cli_session_id: UUID | None = None

    title_baseline: tuple[int, ...] | None = None
    browser_session_id: str | None = None
    browser_signed_in_at: Instant | None = None
    acting_context: ActingContext | None = None

    def browser_binding(self) -> str:
        if (
            self.kind != "account"
            or self.browser_session_id is None
            or (self.acting_context is not None and self.acting_context.session_id is not None)
        ):
            raise AuthorizationError
        return f"browser:{self.browser_session_id}"

    def recent_account_proof(self) -> RecentAccountProof:
        """Return proof of the browser sign-in behind this request, refusing other credentials."""
        self.browser_binding()
        if self.account_id is None or self.browser_signed_in_at is None:
            raise AuthorizationError
        return RecentAccountProof(self.account_id, self.browser_signed_in_at)

    async def allows(
        self,
        permissions: PermissionService,
        node: PermissionNode,
    ) -> bool:
        """Return whether the credential and its account permit the operation.

        Ownerless service credentials need only a matching credential pattern.
        Every other caller, including anonymous callers, also passes through the
        permission service. Changing an account's permissions therefore affects its
        existing keys without editing each key.
        """
        try:
            await self.require(permissions, node)
        except AuthenticationError, CredentialPermissionDeniedError, PermissionDeniedError:
            return False
        return True

    async def require(self, permissions: PermissionService, node: PermissionNode) -> None:
        """Enforce credential and account authority, preserving anonymous 401 responses."""
        try:
            if not self.credential_allows(node):
                raise CredentialPermissionDeniedError(node.name)  # noqa: TRY301 - both denial sources share anonymous handling
            if self.kind != "service" or self.account_id is not None:
                await permissions.require(self.to_actor(), node)
        except (CredentialPermissionDeniedError, PermissionDeniedError) as error:
            if self.kind == "anonymous":
                raise AuthenticationError(error.message, public_context=error.public_context) from error
            raise

    def credential_allows(self, node: PermissionNode) -> bool:
        """Whether the credential itself carries `node`, before its owner is consulted."""
        return any(pattern.matches(node) for pattern in self.nodes)

    def to_actor(self) -> Actor:
        """Return the account subject used for HTTP permission checks.

        No guild is supplied: a permission granted in one Discord server must not
        authorize an HTTP request outside that server.
        """
        if self.acting_context is not None:
            return self.acting_context.effective
        if self.kind == "anonymous":
            return AnonymousActor()
        credential_id = f"browser:{self.browser_session_id}" if self.browser_session_id else self.subject
        scopes = (
            frozenset(pattern.raw for pattern in self.nodes)
            if self.kind == "service" or self.nodes != UNBOUNDED
            else None
        )
        if self.kind == "service" and self.account_id is None:
            return ServiceActor(service_id=self.subject, credential_id=credential_id, credential_scopes=scopes)
        if self.account_id is None:
            raise AuthenticationError
        return UserActor(account_id=self.account_id, credential_id=credential_id, credential_scopes=scopes)

    def context(self) -> ActingContext:
        """Identify the HTTP operator and the subject of application work."""
        return self.acting_context or ActingContext.direct(self.to_actor())

    def application(self, request: Request) -> ApiApplication:
        """Share services between guards, hooks and the handler for this request."""
        state = request.state
        cached: tuple[Caller, ApiApplication] | None = state.get("caller_application")
        # A request can switch callers during impersonation. Equality omits audit IDs.
        if cached is not None and cached[0] is self:
            return cached[1]
        runtime: ApplicationRuntime[ApiApplication] = request.app.state.runtime
        application = runtime.open(self.context())
        state.caller_application = (self, application)
        return application

    def require_account_id(self) -> int:
        """Return the account authenticated by this credential."""
        if self.account_id is None:
            raise AuthenticationError
        return self.account_id


UNBOUNDED = frozenset({Pattern.parse("**")})
"""A credential that is not itself narrowed; its holder's own authority decides."""

ANONYMOUS = Caller(kind="anonymous", subject="anonymous", nodes=UNBOUNDED)
"""No credential restriction; the permission service still checks the anonymous subject."""


def requires(node: PermissionNode | str) -> Callable[[ASGIConnection, BaseRouteHandler], Awaitable[None]]:
    """Require credential scopes and account authority before running the handler.

    Anonymous denials are authentication errors; authenticated denials are
    authorization errors. Object ownership remains the application's concern.
    """
    required = CATALOGUE[node] if isinstance(node, str) else node

    async def check(connection: ASGIConnection, _handler: BaseRouteHandler) -> None:
        request = Request(connection.scope)
        caller = await current_caller(request)
        await caller.require(caller.application(request).permissions, required)

    return check


async def current_caller(request: Request) -> Caller:
    """Resolve credentials once per request, including calls from pre-handler hooks."""
    cached = request.scope.get("user")
    if isinstance(cached, Caller):
        return cached
    caller = await authenticated_caller(request)
    handle = request.headers.get("Squid-Impersonation-Session")
    if handle is not None:
        try:
            session_id = UUID(handle)
        except ValueError:
            raise AuthorizationError from None
        binding = caller.browser_binding()
        operator = caller.to_actor()
        if not isinstance(operator, UserActor):
            raise AuthorizationError
        operation = getattr(request.scope.get("route_handler"), "operation_id", None) or request.method
        resource_ids = [f"{key}={value}" for key, value in request.path_params.items() if isinstance(value, int | UUID)]
        operation = " ".join((operation, *resource_ids))
        resolved = await caller.application(request).impersonation.use(binding, session_id, operation)
        target = resolved.target
        effective = replace(operator, account_id=target.id, audit_use_id=resolved.use_id)
        caller = replace(
            caller,
            account_id=target.id,
            subject=f"impersonation:{session_id}",
            acting_context=replace(caller.context(), effective=effective, session_id=session_id),
        )
    request.scope["user"] = caller
    request.scope["auth"] = caller.kind
    return caller


async def authenticated_caller(request: Request) -> Caller:
    credential = request.state.get("authenticated_caller")
    if isinstance(credential, Caller):
        return credential
    credential = await _authenticate_caller(request)
    credential = replace(credential, acting_context=credential.context())
    request.state.authenticated_caller = credential
    return credential


async def _authenticate_caller(request: Request) -> Caller:
    """Resolve a browser session, API key, CLI session, or Minecraft player grant.

    An Authorization header takes precedence over the browser cookie. With
    neither, return the anonymous caller. Browser writes also require matching
    CSRF cookie and header values. Invalid supplied credentials raise
    AuthenticationError rather than falling back to another credential.
    """
    authorization = request.headers.get("Authorization")
    if authorization is None:
        session_token = request.cookies.get("__Host-squid_session")
        if session_token is None:
            return ANONYMOUS
        web_auth = ANONYMOUS.application(request).web_auth
        if web_auth is None:
            return ANONYMOUS
        identity = await web_auth.authenticate(session_token)
        if identity is None:
            operation = getattr(request.scope.get("route_handler"), "operation_id", None)
            if operation in {
                "browser_session_get",
                "browser_providers_list",
                "browser_authorization_start",
                "browser_authorization_callback",
            }:
                return ANONYMOUS
            raise AuthenticationError
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            csrf_cookie = request.cookies.get("squid_csrf")
            csrf_header = request.headers.get("CSRF-Token")
            if (
                csrf_cookie is None
                or csrf_header is None
                or not hmac.compare_digest(csrf_cookie.encode(), csrf_header.encode())
            ):
                raise AuthorizationError
        return Caller(
            kind="account",
            subject=f"account:{identity.account_id}",
            browser_session_id=identity.session_id,
            title_baseline=identity.title_baseline,
            browser_signed_in_at=identity.signed_in_at,
            nodes=UNBOUNDED,
            account_id=identity.account_id,
        )
    if len(authorization) > 4096:
        raise AuthenticationError
    config = request.app.state.config
    # Compare bytes: compare_digest raises TypeError for non-ASCII strings.
    if hmac.compare_digest(authorization.encode(), config.api.secret.get_secret_value().encode()):
        # The bootstrap credential has no account owner. Its configured patterns
        # are its full authority; account-only operations reject it separately.
        return Caller(
            kind="service",
            subject="legacy-bootstrap",
            nodes=config.api.secret_patterns,
        )
    authenticating = ANONYMOUS.application(request)
    token = authorization.removeprefix("Bearer ")
    if token.startswith(f"{CLI_SESSION_TOKEN_PREFIX}_"):
        cli_authorization = authenticating.cli_authorization
        if cli_authorization is None:
            raise AuthenticationError
        try:
            identity = await cli_authorization.authenticate(token)
        except CliAuthorizationError:
            raise AuthenticationError from None
        return Caller(
            kind="cli",
            subject=f"cli-session:{identity.session_id}",
            nodes=UNBOUNDED,
            account_id=identity.account_id,
            cli_device_id=identity.device_id,
            cli_session_id=identity.session_id,
        )
    if token.startswith(f"{PLAYER_TOKEN_PREFIX}_"):
        players = authenticating.minecraft_player_authorization
        installations = authenticating.minecraft_installations
        if players is None:
            raise AuthenticationError
        try:
            installation_id = request.headers.get("Squid-Installation-ID")
            installation_secret = request.headers.get("Squid-Installation-Secret")
            if installation_id is None and installation_secret is None:
                context = await players.authenticate_fabric_player(token)
            else:
                if installations is None or installation_id is None or installation_secret is None:
                    raise AuthenticationError
                installation = await installations.authenticate_headers(installation_id, installation_secret)
                context = await players.authenticate_paper_player(token, installation)
        except DomainError, ValueError:
            raise AuthenticationError from None
        return Caller(
            kind="minecraft_player",
            subject=f"minecraft-grant:{context.grant_id}",
            nodes=UNBOUNDED,
            account_id=context.account_id,
            minecraft_origin=context.origin.value,
            java_uuid=context.java_uuid,
            installation_id=context.installation_id,
            grant_id=context.grant_id,
        )
    api_keys = authenticating.api_keys
    if api_keys is None:
        raise AuthenticationError
    used_ip = request.client.host if request.client is not None else None
    key = await api_keys.authenticate(token, used_ip=used_ip)
    if key is None:
        raise AuthenticationError
    return Caller(
        kind="service",
        subject=f"api-key:{key.key_id}",
        nodes=key.scopes,
        account_id=key.owner_account_id,
    )


async def current_browser_account_id(caller: NamedDependency[SkipValidation[Caller]]) -> int:
    """Require a signed-in browser account."""
    if caller.kind != "account" or caller.account_id is None:
        raise AuthenticationError
    return caller.require_account_id()


BrowserAccountId = NamedDependency[int]


async def current_browser_context(caller: NamedDependency[SkipValidation[Caller]]) -> ActingContext:
    """Retain browser authority and operator attribution for an authenticated browser."""
    await current_browser_account_id(caller)
    return caller.context()


BrowserContext = NamedDependency[SkipValidation[ActingContext]]


async def prevent_credential_storage(response: Response[Any]) -> Response[Any]:
    """Keep credential-bearing responses out of browser and intermediary caches."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return response


ConsentedAccountId = NamedDependency[int]
"""A signed-in account that has accepted the current notice."""
