"""Authenticate callers before guards and meter them after the IP quota."""

from typing import override

from litestar import Request
from litestar.connection import ASGIConnection
from litestar.middleware.authentication import AbstractAuthenticationMiddleware, AuthenticationResult
from litestar.types import Receive, Scope, Send

from squid.api.dependencies import get_application
from squid.api.rate_limit import enforce_route_rate_limits
from squid.api.security import ANONYMOUS, authenticated_caller, current_caller
from squid.core.actors import current_acting_context, impersonation_use
from squid.core.catalogue.domain.baseline import display_baseline


class CallerAuthenticationMiddleware(AbstractAuthenticationMiddleware):
    """Expose the authenticated caller through Litestar's request.user and request.auth."""

    @override
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        with current_acting_context.set(ANONYMOUS.context()), impersonation_use.set(None), display_baseline.set(None):
            await super().__call__(scope, receive, send)

    @override
    async def authenticate_request(self, connection: ASGIConnection) -> AuthenticationResult:
        # Health and schema routes do not resolve credentials or consume caller quotas.
        path = connection.url.path
        if not (path.startswith("/v1/") or path == "/verify"):
            return AuthenticationResult(user=ANONYMOUS, auth=ANONYMOUS.kind)
        request = Request(connection.scope)
        if hasattr(request.app.state, "rate_limiter"):
            await enforce_route_rate_limits(request, await authenticated_caller(request))
        caller = await current_caller(request)
        context = caller.context()
        request.state.acting_context = context
        current_acting_context.set(context)
        impersonation_use.set(context.effective.audit_reference)
        choice = request.headers.get("Squid-Title-Baseline")
        if request.method == "GET" and choice and choice.isascii() and choice.isdecimal() and len(choice) <= 19:
            application = await get_application(request)
            # The site has already resolved the viewer's preference. Only published tag
            # metadata is accepted here, never wording or permissions from the header.
            options = await application.settings.baseline_preferences(context=context, shared=True)
            display_baseline.set(next((item for item in options.options if item.id == int(choice)), None))
        return AuthenticationResult(user=caller, auth=caller.kind)
