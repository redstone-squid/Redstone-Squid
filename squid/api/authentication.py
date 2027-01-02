"""Authenticate callers before guards and meter them after the IP quota."""

from typing import override

from litestar import Request
from litestar.connection import ASGIConnection
from litestar.middleware.authentication import AbstractAuthenticationMiddleware, AuthenticationResult
from litestar.types import Receive, Scope, Send

from squid.api.rate_limit import enforce_route_rate_limits
from squid.api.security import ANONYMOUS, authenticated_caller, current_caller
from squid.core.actors import current_acting_context
from squid.core.catalogue.domain.baseline import display_baseline


class CallerAuthenticationMiddleware(AbstractAuthenticationMiddleware):
    """Expose the authenticated caller through Litestar's request.user and request.auth."""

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
        current_acting_context.set(context)
        operation = getattr(request.scope.get("route_handler"), "operation_id", None)
        if operation in {
            "browser_session_get",
            "account_builds",
            "account_list_favourites",
            "builds_export",
            "builds_get",
            "builds_summary_get",
            "builds_compare",
            "builds_records",
            "builds_history_list",
            "builds_list",
            "records_export",
            "records_get",
            "records_summary_get",
            "records_list",
            "records_choices",
            "records_changes",
            "records_lookup",
            "credited_name_get",
            "credited_name_summary",
            "collections_list",
            "collections_get",
            "collections_update",
            "collections_entries_add",
            "collections_entries_note",
            "collections_entries_move",
            "collections_entries_remove",
            "catalogue_report_list",
            "creator_suggestion_queue",
            "account_suggestions",
            "creator_history",
            "review_queue_items",
            "vote_session_list",
            "submission_draft_build_preview",
            "submissions_list",
            "submissions_get",
            "submission_draft_record_preview",
            "submission_record_preview",
            "search_export",
            "search_execute",
        }:
            application = caller.application(request)
            if caller.account_id is None or (caller.browser_session_id is not None and context.session_id is None):
                display_baseline.set(await application.settings.resolve_baseline(caller.title_baseline))
            else:
                display_baseline.set(await application.settings.effective_baseline())
        return AuthenticationResult(user=caller, auth=caller.kind)
