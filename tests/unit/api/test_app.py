"""HTTP API transport tests."""

import re

import httpx
import pytest
from litestar import Litestar, get
from litestar.testing import TestClient
from pytest_mock import MockerFixture

from squid.api import app as api_app
from squid.api.errors import PROBLEM_DETAIL_MEDIA_TYPE
from squid.api.revisions import RevisionRequiredError
from squid.api.security import UNBOUNDED, Caller
from squid.core.accounts.application import AccountService
from squid.core.accounts.errors import MinecraftServiceUnavailableError
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.edits.domain import ConcurrentEditError, EditTarget, Revision, RevisionConflictError
from squid.core.errors import DatabaseUnavailableError, ErrorCode, InternalError, StaleRevisionError
from squid.core.permissions.application import PermissionService
from squid.core.submissions.domain import DraftRevisionConflictError
from squid.runtime import ApplicationRuntime
from tests.unit.api.fakes import (
    NONEXISTENT_UUID,
    TEST_CONFIG,
    TEST_SYNERGY_SECRET,
    TEST_UUID,
    TEST_VERIFICATION_CODE,
    MockDatabaseManager,
    MockErrorReports,
    build_app,
)


def test_run_api_configures_proxy_headers(mocker: MockerFixture) -> None:
    api_config = TEST_CONFIG.api.model_copy(update={"port": 8123, "trusted_proxy_ips": ("127.0.0.1", "10.0.0.0/8")})
    config = TEST_CONFIG.model_copy(update={"api": api_config})
    run = mocker.patch("uvicorn.run")

    api_app._run_api(config)

    run.assert_called_once()
    assert run.call_args.args == ("squid.api.app:create_worker_app",)
    assert run.call_args.kwargs["factory"] is True
    assert run.call_args.kwargs["workers"] == 2
    assert run.call_args.kwargs["proxy_headers"] is True
    assert run.call_args.kwargs["forwarded_allow_ips"] == ["127.0.0.1", "10.0.0.0/8"]


def test_worker_factory_owns_logging_and_telemetry(mocker: MockerFixture) -> None:
    mocker.patch.object(api_app, "load_or_exit", return_value=TEST_CONFIG)
    logging = mocker.patch.object(api_app, "configure_api_logging")
    telemetry = mocker.patch.object(api_app, "configure_observability")
    register = mocker.patch.object(api_app.atexit, "register")
    create_app = mocker.patch.object(api_app, "create_api_app")

    assert api_app.create_worker_app() is create_app.return_value

    logging.assert_called_once_with(TEST_CONFIG.logging, dev_mode=TEST_CONFIG.development_mode)
    telemetry.assert_called_once_with(TEST_CONFIG.observability, service_name="api")
    register.assert_called_once_with(telemetry.return_value.shutdown)
    create_app.assert_called_once_with(config=TEST_CONFIG)


def test_liveness_and_readiness_have_distinct_endpoints(client: httpx.Client, mocker: MockerFixture) -> None:
    assert client.get("/livez").json() == {"status": "ok"}
    assert client.get("/readyz").json() == {"status": "ready"}
    assert client.get("/health").json() == {"status": "ready"}

    mocker.patch.object(ApplicationRuntime, "ready", side_effect=DatabaseUnavailableError())
    assert client.get("/livez").status_code == 200
    for path in ("/readyz", "/health"):
        failure = client.get(path)
        assert failure.status_code == 503
        assert failure.json() == {"status": "not_ready"}


def test_missing_authorization_header_returns_401(client: httpx.Client):
    resp = client.post("/verify", json={"uuid": str(TEST_UUID)})
    assert resp.status_code == 401
    assert resp.headers["content-type"].startswith(PROBLEM_DETAIL_MEDIA_TYPE)
    payload = resp.json()
    assert payload["title"] == "Unauthorized"
    assert payload["code"] == ErrorCode.UNAUTHORIZED


def test_wrong_authorization_header_returns_401(client: httpx.Client):
    resp = client.post(
        "/verify",
        json={"uuid": str(TEST_UUID)},
        headers={"Authorization": "wrong-secret"},
    )
    assert resp.status_code == 401
    assert resp.headers["content-type"].startswith(PROBLEM_DETAIL_MEDIA_TYPE)
    assert resp.json()["code"] == ErrorCode.UNAUTHORIZED
    assert resp.json()["detail"] == "Unauthorized."


def test_user_not_found_returns_400(client: httpx.Client):
    resp = client.post(
        "/verify",
        json={"uuid": str(NONEXISTENT_UUID)},
        headers={"Authorization": TEST_SYNERGY_SECRET},
    )
    assert resp.status_code == 404
    assert resp.headers["content-type"].startswith(PROBLEM_DETAIL_MEDIA_TYPE)
    assert resp.json()["code"] == ErrorCode.MINECRAFT_ACCOUNT_NOT_FOUND
    assert resp.json()["context"] == {"minecraft_uuid": str(NONEXISTENT_UUID)}


def test_success_returns_verification_code(client: httpx.Client):
    resp = client.post(
        "/verify",
        json={"uuid": str(TEST_UUID)},
        headers={"Authorization": TEST_SYNERGY_SECRET},
    )
    assert resp.status_code == 201
    assert resp.json() == TEST_VERIFICATION_CODE


def test_anonymous_frontend_cannot_fetch_a_csrf_token(client: httpx.Client) -> None:
    response = client.get("/v1/auth/csrf", headers={"Origin": "https://catalogue.test"})

    assert response.status_code == 401
    assert "csrf_token" not in response.text


def test_internal_error_is_redacted_and_correlated(app_factory: tuple[Litestar, MockDatabaseManager]) -> None:
    app, _database = app_factory

    @get("/boom")
    async def boom() -> None:
        raise InternalError(
            "Sensitive database detail.",
            context={"secret": "do-not-expose"},
            developer_action="Inspect the database.",
        )

    app.register(boom)

    with TestClient(app, raise_server_exceptions=False) as internal_client:
        response = internal_client.get("/boom", headers={"Request-Id": "a" * 32})

    assert response.status_code == 500
    assert response.json()["detail"] == "An internal server error occurred."
    assert response.json()["code"] == ErrorCode.INTERNAL_ERROR
    assert "Sensitive" not in response.text
    assert "secret" not in response.text
    assert "error_id" not in response.json()
    assert response.headers["Request-Id"] == "a" * 32


def test_service_unavailable_is_safe_and_correlated(app_factory: tuple[Litestar, MockDatabaseManager]) -> None:
    app, _database = app_factory

    @get("/unavailable")
    async def unavailable() -> None:
        raise MinecraftServiceUnavailableError(
            "Mojang returned sensitive diagnostics.",
            context={"secret": "do-not-expose"},
        )

    app.register(unavailable)

    with TestClient(app, raise_server_exceptions=False) as internal_client:
        response = internal_client.get("/unavailable")

    assert response.status_code == 503
    assert response.json()["detail"] == "A required service is temporarily unavailable. Please try again later."
    assert response.json()["code"] == ErrorCode.MINECRAFT_SERVICE_UNAVAILABLE
    assert response.json()["resource"] == "minecraft_account"
    assert "sensitive" not in response.text
    assert "secret" not in response.text
    assert "error_id" not in response.json()
    assert re.fullmatch(r"[A-Za-z0-9._-]{8,128}", response.headers["Request-Id"])


def test_database_unavailable_is_a_503_logged_in_one_line(
    app_factory: tuple[Litestar, MockDatabaseManager], caplog: pytest.LogCaptureFixture
) -> None:
    """Shedding load fails many requests the same way; a traceback each would flood the logs."""
    app, _database = app_factory

    @get("/exhausted")
    async def exhausted() -> None:
        raise DatabaseUnavailableError from TimeoutError("QueuePool limit reached")

    app.register(exhausted)

    with TestClient(app, raise_server_exceptions=False) as internal_client:
        response = internal_client.get("/exhausted", headers={"Request-Id": "c" * 32})

    assert response.status_code == 503
    (logged,) = [record for record in caplog.records if record.name == "squid.api.errors"]
    assert logged.getMessage() == f"Database unavailable [request_id={'c' * 32}]: TimeoutError"
    assert logged.exc_info is None


def test_unhandled_exception_still_carries_request_id(app_factory: tuple[Litestar, MockDatabaseManager]) -> None:
    """ServerErrorMiddleware renders bare exceptions outside the correlation middleware.

    The exception handler must still emit the caller's Request-Id after that middleware raises.
    """
    app, _database = app_factory

    @get("/unhandled")
    async def unhandled() -> None:
        raise RuntimeError("boom")

    app.register(unhandled)

    with TestClient(app, raise_server_exceptions=False) as internal_client:
        response = internal_client.get("/unhandled", headers={"Request-Id": "b" * 32})

    assert response.status_code == 500
    assert "error_id" not in response.json()
    assert response.headers["Request-Id"] == "b" * 32


def test_failures_are_captured_under_the_request_id_the_caller_sees() -> None:
    """The response header must identify the same stored report staff will look up."""
    reports = MockErrorReports()
    app, _database = build_app(error_reports=reports)

    @get("/boom")
    async def boom() -> None:
        raise InternalError("Sensitive database detail.")

    app.register(boom)

    @get("/unhandled")
    async def unhandled() -> None:
        raise RuntimeError("boom")

    app.register(unhandled)

    with TestClient(app, raise_server_exceptions=False) as internal_client:
        internal_client.get("/boom", headers={"Request-Id": "c" * 32})
        internal_client.get("/unhandled", headers={"Request-Id": "d" * 32})

    assert [call["correlation_id"] for call in reports.calls] == ["c" * 32, "d" * 32]
    assert [call["reference"] for call in reports.calls] == ["c" * 12, "d" * 12]
    assert {call["surface"] for call in reports.calls} == {"http"}
    assert [call["origin"] for call in reports.calls] == ["GET /boom", "GET /unhandled"]


def test_a_validation_failure_is_not_captured() -> None:
    """Request validation errors are returned to the caller without storing an incident."""
    reports = MockErrorReports()
    app, _database = build_app(error_reports=reports)

    with TestClient(app, raise_server_exceptions=False) as internal_client:
        response = internal_client.get("/v1/builds", params={"page_size": "not-a-number"})

    assert response.status_code == 422
    assert reports.calls == []


def test_editors_requiring_a_revision_return_428_when_the_header_is_missing(
    client: httpx.Client, mocker: MockerFixture
) -> None:
    caller = Caller(kind="account", subject="account:1", account_id=1, nodes=UNBOUNDED)
    mocker.patch("squid.api.security._authenticate_caller", return_value=caller)
    mocker.patch.object(PermissionService, "require")
    mocker.patch.object(AccountService, "resolve_public_id", return_value=2)

    category = client.put("/v1/builds/42/category", json={"category": "Extender"})
    clear = client.delete(f"/v1/accounts/{TEST_UUID}/profile")

    assert category.status_code == 428, category.text
    assert clear.status_code == 428, clear.text


def test_revision_errors_use_http_preconditions(app_factory: tuple[Litestar, MockDatabaseManager]) -> None:
    app, _database = app_factory

    @get("/revision-required")
    async def revision_required() -> None:
        raise RevisionRequiredError

    app.register(revision_required)

    @get("/revision-mismatch")
    async def revision_mismatch() -> None:
        raise BuildRevisionMismatchError(42, expected=3, current=4)

    app.register(revision_mismatch)

    with TestClient(app, raise_server_exceptions=False) as internal_client:
        required = internal_client.get("/revision-required")
        mismatch = internal_client.get("/revision-mismatch")

    assert required.status_code == 428
    assert required.json()["code"] == ErrorCode.REVISION_REQUIRED
    assert mismatch.status_code == 412
    assert mismatch.json()["code"] == ErrorCode.REVISION_CONFLICT
    assert mismatch.json()["context"] == {"build_id": 42, "expected": 3, "current": 4}


@pytest.mark.parametrize(
    ("error", "context"),
    [
        (RevisionConflictError(Revision(EditTarget("account", "7"), 2), 3), {"expected": 2, "current": 3}),
        (DraftRevisionConflictError(expected=0, current=1), {"expected": 0, "current": 1}),
        (ConcurrentEditError(), {}),
    ],
)
def test_revision_conflicts_share_one_code(
    app_factory: tuple[Litestar, MockDatabaseManager], error: StaleRevisionError, context: dict[str, int]
) -> None:
    app, _database = app_factory

    @get("/conflict")
    async def conflict() -> None:
        raise error

    app.register(conflict)

    with TestClient(app, raise_server_exceptions=False) as internal_client:
        response = internal_client.get("/conflict")

    assert response.status_code == 412
    assert response.json()["code"] == ErrorCode.REVISION_CONFLICT
    assert response.json().get("context", {}) == context
