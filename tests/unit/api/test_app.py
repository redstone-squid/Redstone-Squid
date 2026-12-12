"""HTTP API transport tests."""

import httpx
from litestar import Litestar, get
from litestar.testing import TestClient
from pytest_mock import MockerFixture

from squid.api.errors import PROBLEM_DETAIL_MEDIA_TYPE
from squid.api.revisions import RevisionRequiredError
from squid.api.security import UNBOUNDED, Caller
from squid.core.accounts.application import AccountService
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.errors import DatabaseUnavailableError, ErrorCode, InternalError
from squid.core.permissions.application import PermissionService
from squid.runtime import ApplicationRuntime
from tests.unit.api.fakes import (
    TEST_SYNERGY_SECRET,
    TEST_UUID,
    TEST_VERIFICATION_CODE,
    MockDatabaseManager,
)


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


def test_success_returns_verification_code(client: httpx.Client):
    resp = client.post(
        "/verify",
        json={"uuid": str(TEST_UUID)},
        headers={"Authorization": TEST_SYNERGY_SECRET},
    )
    assert resp.status_code == 201
    assert resp.json() == TEST_VERIFICATION_CODE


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
