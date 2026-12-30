"""Browser session snapshot used by server-rendered pages."""

from dataclasses import dataclass
from uuid import UUID

from litestar import Request, delete, get, post
from litestar.di import NamedDependency, Provide
from litestar.params import FromPath, JSONBody, SkipValidation
from whenever import Instant

from squid.api.contract import ANONYMOUS, WEB, WEB_WRITE, browser_only, contract
from squid.api.dependencies import Application, CurrentCaller
from squid.api.idempotency import IdempotencyKey, reserve_idempotent_request_for
from squid.api.private_responses import private_response
from squid.api.security import requires
from squid.api.v1.browser_views import BrowserViews, SessionSnapshot
from squid.core.accounts.errors import AccountNotFoundError
from squid.core.catalogue.domain.baseline import BaselinePreferences
from squid.core.permissions.domain.catalogue import ACCOUNT_IMPERSONATE


@get("/session", operation_id="browser_session_get", security=[ANONYMOUS, WEB], opt=contract(cli=browser_only()))
@private_response
async def session_snapshot(caller: CurrentCaller, application: Application) -> SessionSnapshot:
    """Return user, global permissions and header counts for the current browser."""
    return await BrowserViews(application, caller).session()


@dataclass
class StartImpersonation:
    account_id: UUID
    reason: str


async def reserve_session_change(
    request: Request, caller: CurrentCaller, idempotency_key: IdempotencyKey = None
) -> None:
    await reserve_idempotent_request_for(request, caller, idempotency_key, namespace=caller.browser_binding())


@post(
    "/impersonation",
    operation_id="browser_impersonation_start",
    security=[WEB_WRITE],
    guards=[requires(ACCOUNT_IMPERSONATE)],
    dependencies={"_reservation": Provide(reserve_session_change)},
    opt=contract(cli=browser_only(), scopes=(ACCOUNT_IMPERSONATE.name,)),
)
@private_response
async def start_impersonation(
    data: JSONBody[StartImpersonation],
    caller: CurrentCaller,
    application: Application,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> UUID:
    """Start debugging as an account. Send the returned UUID in Squid-Impersonation-Session."""
    binding = caller.browser_binding()
    target_id = await application.accounts.resolve_public_id(data.account_id)
    session = await application.impersonation.start(binding, target_id, data.reason)
    return session.id


@dataclass(frozen=True, slots=True)
class ImpersonationDetails:
    account_id: UUID
    reason: str
    expires_at: Instant
    revoked_at: Instant | None


@get(
    "/impersonation/{session_id:uuid}",
    operation_id="browser_impersonation_get",
    security=[WEB],
    opt=contract(cli=browser_only()),
)
@private_response
async def inspect_impersonation(
    session_id: FromPath[UUID], caller: CurrentCaller, application: Application
) -> ImpersonationDetails:
    """Inspect a session belonging to the current browser login."""
    session = await application.impersonation.inspect(caller.browser_binding(), session_id)
    target = await application.accounts.get_account_by_id(session.target_id)
    if target is None:
        raise AccountNotFoundError(session.target_id)
    return ImpersonationDetails(target.public_account_id, session.reason, session.expires_at, session.revoked_at)


@delete(
    "/impersonation/{session_id:uuid}",
    operation_id="browser_impersonation_stop",
    dependencies={"_reservation": Provide(reserve_session_change)},
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
)
async def stop_impersonation(
    session_id: FromPath[UUID],
    caller: CurrentCaller,
    application: Application,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> None:
    """Revoke a debugging session belonging to the current browser login."""
    await application.impersonation.stop(caller.browser_binding(), session_id)


@dataclass(frozen=True)
class TimeZonePreference:
    time_zone: str | None
    """IANA name, such as Europe/Berlin, or null when none is saved."""


@get("/settings/time-zone", operation_id="time_zone_get", security=[ANONYMOUS, WEB], opt=contract(cli=browser_only()))
@private_response
async def time_zone(caller: CurrentCaller, application: Application) -> TimeZonePreference:
    """Return the signed-in account's saved time zone."""
    return TimeZonePreference(await application.settings.time_zone())


@post(
    "/settings/time-zone",
    operation_id="time_zone_set",
    dependencies={"_reservation": Provide(reserve_session_change)},
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
)
@private_response
async def set_time_zone(
    data: JSONBody[TimeZonePreference],
    caller: CurrentCaller,
    application: Application,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> TimeZonePreference:
    """Save the account's time zone. Accepts a city name as well. Null clears it."""
    caller.browser_binding()
    return TimeZonePreference(await application.settings.save_time_zone(data.time_zone))


@get("/title-baseline", operation_id="title_baseline_get", security=[ANONYMOUS, WEB], opt=contract(cli=browser_only()))
@private_response
async def title_baseline(caller: CurrentCaller, application: Application) -> BaselinePreferences:
    """Return the available title conventions and the signed-in viewer's saved choice."""
    return await application.settings.baseline_preferences()


@dataclass(frozen=True)
class TitleBaselineChoice:
    selection: tuple[int, ...] | None


@post(
    "/title-baseline",
    operation_id="title_baseline_set",
    dependencies={"_reservation": Provide(reserve_session_change)},
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
)
@private_response
async def set_title_baseline(
    data: JSONBody[TitleBaselineChoice],
    caller: CurrentCaller,
    application: Application,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> TitleBaselineChoice:
    """Save the selection for this browser account. Null follows the default, an empty array disables it."""
    caller.browser_binding()
    await application.settings.save_title_preference(data.selection)
    return data
