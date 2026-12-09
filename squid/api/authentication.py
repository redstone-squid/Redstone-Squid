"""Authenticate callers before guards and meter them after the IP quota."""

from typing import override

from litestar import Request
from litestar.connection import ASGIConnection
from litestar.enums import ScopeType
from litestar.middleware.authentication import AbstractAuthenticationMiddleware, AuthenticationResult
from litestar.types import ASGIApp, Receive, Scope, Send

from squid.api.dependencies import get_application
from squid.api.rate_limit import enforce_route_rate_limits
from squid.api.security import ANONYMOUS, authenticated_caller, current_caller
from squid.core.actors import current_acting_context
from squid.core.cache import TtlCache
from squid.core.catalogue.domain.baseline import BaselinePreferences, display_baseline


class CallerAuthenticationMiddleware(AbstractAuthenticationMiddleware):
    """Expose the authenticated caller through Litestar's request.user and request.auth."""

    def __init__(self, app: ASGIApp, baselines: TtlCache[str, BaselinePreferences]) -> None:
        super().__init__(app, scopes={ScopeType.HTTP})
        self._baselines = baselines

    @override
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        with current_acting_context.set(ANONYMOUS.context()), display_baseline.set(None):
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
        operation = getattr(request.scope.get("route_handler"), "operation_id", None)
        if operation in {
            "browser_session_get",
            "account_credited_builds",
            "account_list_favourites",
            "builds_export",
            "builds_get",
            "builds_history_list",
            "builds_list",
            "records_export",
            "records_get",
            "records_list",
            "records_categories",
            "records_choices",
            "records_series",
            "records_changes",
            "records_lookup",
            "records_lookup_published",
            "creator_alias_get",
            "creator_name_summary",
            "collections_get",
            "submissions_list",
            "submissions_get",
            "submission_draft_record_preview",
            "submission_record_preview",
            "search_export",
            "search_execute",
        }:
            application = await get_application(request)
            if caller.account_id is None or (caller.browser_session_id is not None and context.session_id is None):

                async def load_shared() -> BaselinePreferences:
                    return await application.settings.baseline_preferences(shared=True)

                if caller.title_baseline != ():
                    shared = await self._baselines.get("catalogue", load_shared)
                    display_baseline.set(shared.resolve(caller.title_baseline))
            else:
                display_baseline.set(await application.settings.effective_baseline())
        return AuthenticationResult(user=caller, auth=caller.kind)
