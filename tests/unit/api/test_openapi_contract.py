"""Deterministic audits for the canonical HTTP API contract."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from litestar import Litestar, Router, get, post
from litestar.testing import TestClient

from scripts import export_openapi
from squid import PROJECT_ROOT
from squid.api.app import create_api_app
from squid.api.capabilities import API_FEATURES
from squid.api.contract import ANONYMOUS, WEB, contract, transport_only, validate_contract
from squid.api.errors import ProblemDetail
from squid.api.openapi import openapi_document
from tests.unit.api.fakes import TEST_SYNERGY_SECRET, build_app

OPENAPI_DOCUMENT = PROJECT_ROOT / "contracts" / "openapi.json"
_HTTP_METHODS = ("get", "post", "put", "patch", "delete")


@pytest.fixture(scope="module")
def contract_app() -> Litestar:
    return create_api_app()


@pytest.fixture(scope="module")
def document(contract_app: Litestar) -> dict[str, Any]:
    return openapi_document(contract_app)


@pytest.fixture(scope="module")
def native_schema(contract_app: Litestar) -> dict[str, Any]:
    return contract_app.openapi_schema.to_schema()


def _document_operations(document: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    """Return every (path, method, operation) triple for a schema-included HTTP operation."""
    return [
        (path, method, operation)
        for path, path_item in document["paths"].items()
        for method in _HTTP_METHODS
        if (operation := path_item.get(method)) is not None
    ]


# Keep the request invalid while varying language headers, so each case exercises a localized
# problem response rather than a successful handler. These are fixed cases, not generated fuzz input.
def test_api_never_errors_on_accept_language(client: httpx.Client) -> None:
    for accept_language in ("en", "zh-CN", "zh-TW", "fr-FR;q=0.9,*;q=0.1", "not-a-locale-tag", ""):
        response = client.post(
            "/verify",
            json={"uuid": "not-a-uuid"},
            headers={"Authorization": TEST_SYNERGY_SECRET, "Accept-Language": accept_language},
        )
        assert response.status_code < 500
        problem = response.json()
        assert isinstance(problem["title"], str)
        assert problem["title"]
        assert isinstance(problem["detail"], str)
        assert problem["detail"]


@pytest.mark.parametrize(
    ("method", "previous", "current"),
    [
        ("get", "/health", "/readyz"),
        ("post", "/verify", "/v1/verify"),
        ("post", "/v1/records/{record_id}/recompute", "/v1/records/{record_id}/recomputations"),
        ("post", "/v1/records/recomputes", "/v1/records/recomputations"),
        ("get", "/v1/records/recompute-queue", "/v1/records/recomputations"),
    ],
)
def test_compatibility_aliases(document: dict[str, Any], method: str, previous: str, current: str) -> None:
    alias = document["paths"][previous][method]
    canonical = document["paths"][current][method]
    assert canonical.get("deprecated") is not True
    assert alias == {
        **canonical,
        "deprecated": True,
        "operationId": canonical["operationId"] + "_compatibility",
        "x-squid-cli": {"classification": "compatibility-alias", "canonical_operation_id": canonical["operationId"]},
    }


def test_catalogue_extensions_are_registered_in_openapi(document: dict[str, Any]) -> None:
    schemas = document["components"]["schemas"]

    assert {"preview", "version_spec", "versions", "opening_time", "closing_time"} <= set(
        schemas["PublicBuildSummary"]["properties"]
    )
    assert "key" in schemas["PublicBuildTag"]["properties"]
    assert "holder_builds" in schemas["RecordView"]["properties"]
    assert "500" in document["paths"]["/v1/records/{record_id}"]["get"]["responses"]


def test_build_creation_requires_the_durable_submission_workflow(document: dict[str, Any]) -> None:

    assert "post" not in document["paths"]["/v1/builds"]
    assert "DoorSubmission" not in document["components"]["schemas"]
    assert "202" in document["paths"]["/v1/submissions/drafts/{draft_id}/attempts"]["post"]["responses"]


def test_every_mutating_operation_accepts_an_idempotency_key(document: dict[str, Any]) -> None:
    streaming_retries = {
        ("/v1/submissions/drafts/{draft_id}/media/{kind}", "post"): ("query", "upload_id"),
        ("/v1/submissions/drafts/{draft_id}/schematics/{upload_id}", "put"): ("path", "upload_id"),
        ("/v1/submissions/drafts/{draft_id}/supplied-files/{source_id}", "put"): ("path", "source_id"),
    }

    for path, path_item in document["paths"].items():
        for method in ("post", "put", "patch", "delete"):
            operation = path_item.get(method)
            if operation is None:
                continue
            # These reads accept structured queries and produce no writes to replay.
            if method == "post" and path in {
                "/v1/records/lookup",
                "/v1/records/lookup/published",
                "/v1/builds/door-expansion/review",
            }:
                continue
            parameters = [*path_item.get("parameters", []), *operation.get("parameters", [])]
            if (path, method) in streaming_retries:
                assert any(
                    (parameter.get("in"), parameter.get("name")) == streaming_retries[(path, method)]
                    for parameter in parameters
                ), f"{method.upper()} {path} lacks its streaming-safe retry UUID"
                continue
            assert any(
                parameter.get("in") == "header" and parameter.get("name") == "Idempotency-Key"
                for parameter in parameters
            ), f"{method.upper()} {path} does not declare Idempotency-Key"


def test_openapi_export_is_cwd_independent_and_byte_deterministic(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    destination = tmp_path / "generated" / "openapi.json"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(export_openapi, "OUTPUT_PATH", destination)

    export_openapi.main()

    assert destination.read_bytes() == OPENAPI_DOCUMENT.read_bytes()


_CLASSIFICATIONS = frozenset({"command", "browser-only", "transport-only", "internal", "compatibility-alias"})


def test_every_operation_has_stable_cli_and_security_metadata(document: dict[str, Any]) -> None:

    identifiers: list[str] = []
    command_paths: list[str] = []
    for _path, _method, operation in _document_operations(document):
        assert operation["operationId"]
        assert operation["security"]
        cli = operation["x-squid-cli"]
        assert cli["classification"] in _CLASSIFICATIONS
        identifiers.append(operation["operationId"])
        if cli["classification"] == "command":
            assert cli["interaction"] in {"direct", "browser-continuation"}
            assert set(cli["required_api_features"]) <= API_FEATURES
            command_paths.append(cli["command"])

    assert len(identifiers) == len(set(identifiers))
    assert len(command_paths) == len(set(command_paths))


def test_every_operation_response_declares_the_request_id_header(document: dict[str, Any]) -> None:
    assert document["components"]["headers"]["RequestId"]["schema"]["pattern"] == "^[A-Za-z0-9._-]{8,128}$"

    for path, method, operation in _document_operations(document):
        for status_code, response in operation["responses"].items():
            assert response["headers"]["Request-Id"] == {"$ref": "#/components/headers/RequestId"}, (
                f"{method.upper()} {path} {status_code} lacks the Request-Id header"
            )


def test_openapi_declares_authentication_alternatives_and_scopes(document: dict[str, Any]) -> None:
    schemes = document["components"]["securitySchemes"]
    assert {"ApiCredential", "WebSession", "CsrfToken", "DeviceSession"} <= schemes.keys()
    assert document["paths"]["/v1/capabilities"]["get"]["security"] == [{}]
    assert document["paths"]["/v1/auth/logout"]["post"]["security"] == [{"WebSession": [], "CsrfToken": []}]
    assert document["paths"]["/v1/cli/auth/sessions/current"]["delete"]["security"] == [{"DeviceSession": []}]
    assert document["paths"]["/v1/verify"]["post"]["x-required-api-scopes"] == ["account.verify.relay"]


def test_openapi_declares_submission_draft_producer_links(document: dict[str, Any]) -> None:
    operation_locations = {
        operation["operationId"]: (path, method) for path, method, operation in _document_operations(document)
    }

    for producer, status, name, target, parameter in [
        ("submission_draft_create", "201", "GetCreatedDraft", "submission_draft_get", "$response.body#/id"),
        ("submission_draft_create", "201", "ChangeCreatedDraft", "submission_draft_change", "$response.body#/id"),
        (
            "submission_draft_create",
            "201",
            "FinalizeCreatedDraft",
            "submission_finalization_start",
            "$response.body#/id",
        ),
        ("submission_draft_create", "201", "DeleteCreatedDraft", "submission_draft_delete", "$response.body#/id"),
        ("submission_draft_change", "200", "ChangeDraftAgain", "submission_draft_change", "$response.body#/draft/id"),
        (
            "submission_draft_change",
            "200",
            "FinalizeChangedDraft",
            "submission_finalization_start",
            "$response.body#/draft/id",
        ),
        (
            "submission_finalization_start",
            "202",
            "GetFinalization",
            "submission_finalization_get",
            "$response.body#/draft_id",
        ),
        (
            "submission_finalization_start",
            "202",
            "DeleteFinalizedDraft",
            "submission_draft_delete",
            "$response.body#/draft_id",
        ),
        ("submission_draft_delete", "204", "UseAfterDeletedDraft", "submission_draft_get", "$request.path.draft_id"),
    ]:
        path, method = operation_locations[producer]
        link = document["paths"][path][method]["responses"][status]["links"][name]
        assert link["operationId"] == target
        assert link["parameters"] == {"draft_id": parameter}


def test_validate_contract_rejects_a_route_without_an_operation_id() -> None:
    @get("/bare", sync_to_thread=False)
    def bare() -> dict[str, str]:
        return {}

    app = Litestar(route_handlers=[bare])

    with pytest.raises(ValueError, match="no explicit operation_id"):
        validate_contract(app)


def test_validate_contract_rejects_a_route_missing_contract_metadata() -> None:
    @get("/bare", operation_id="bare_get", sync_to_thread=False)
    def bare() -> dict[str, str]:
        return {}

    app = Litestar(route_handlers=[bare])

    with pytest.raises(ValueError, match="no declared contract"):
        validate_contract(app)


def test_validate_contract_accepts_a_route_declared_through_contract() -> None:
    @get(
        "/bare",
        operation_id="bare_get",
        security=[ANONYMOUS],
        opt=contract(cli=transport_only()),
        sync_to_thread=False,
    )
    def bare() -> dict[str, str]:
        return {}

    app = Litestar(route_handlers=[bare])

    validate_contract(app)


def test_cli_command_operations_have_untranslated_fixtures(document: dict[str, Any]) -> None:
    fixture_path = OPENAPI_DOCUMENT.parent / "fixtures" / "cli-operations.json"
    fixtures = json.loads(fixture_path.read_text(encoding="utf-8"))
    commands = {
        operation["operationId"]
        for _path, _method, operation in _document_operations(document)
        if operation["x-squid-cli"]["classification"] == "command"
    }

    assert fixtures["version"] == 1
    assert set(fixtures["operations"]) == commands
    for operation_id, fixture in fixtures["operations"].items():
        assert fixture["success"]["status"] in {200, 201, 202, 204}
        assert fixture["problem"]["status"] >= 400
        problem = ProblemDetail.model_validate(fixture["problem"]["body"])
        assert problem.status == fixture["problem"]["status"]
        assert problem.code is not None
        if operation_id == "submission_media_upload":
            assert fixture["request"]["headers"]["Content-Type"] == "image/png"
            assert fixture["request"]["boundary"] == "raw request body is the exact file byte sequence"


def test_served_openapi_matches_exported_contract(document: dict[str, Any]) -> None:
    app, _database = build_app()
    with TestClient(app) as client:
        response = client.get("/schema/openapi.json")
    assert response.status_code == 200
    assert response.json() == document


def test_validation_details_do_not_echo_submitted_values(client: httpx.Client) -> None:
    response = client.get("/v1/builds", params={"status": "private-submitted-value"})
    assert response.status_code == 422
    assert "private-submitted-value" not in json.dumps(response.json()["context"])


def test_versioned_routes_declare_rate_limits_and_input_validation(document: dict[str, Any]) -> None:
    for path, _method, operation in _document_operations(document):
        if path.startswith("/v1/"):
            assert "429" in operation["responses"]
        if operation.get("parameters") or operation.get("requestBody"):
            assert "422" in operation["responses"]
    assert "429" not in document["paths"]["/livez"]["get"]["responses"]


def test_readiness_and_build_responses_declare_the_wire_shapes(document: dict[str, Any]) -> None:
    paths = document["paths"]
    for path in ("/readyz", "/health"):
        responses = paths[path]["get"]["responses"]
        for status, model, state in (("200", "ReadyResponse", "ready"), ("503", "NotReadyResponse", "not_ready")):
            response = responses[status]
            assert response["content"]["application/json"]["schema"] == {"$ref": f"#/components/schemas/{model}"}
            assert "RateLimit" not in response["headers"]
            schema = document["components"]["schemas"][model]
            assert schema["required"] == ["status"]
            assert schema["additionalProperties"] is False
            assert schema["properties"]["status"]["const"] == state
    assert paths["/health"]["get"]["deprecated"]
    assert paths["/verify"]["post"]["deprecated"]

    edits = paths["/v1/builds/{build_id}"]["patch"]["responses"]
    for status, model in (("200", "BuildDetail"), ("202", "BuildEditReview")):
        assert edits[status]["content"]["application/json"]["schema"] == {"$ref": f"#/components/schemas/{model}"}
        assert "ETag" in edits[status]["headers"]
    assert {"Build-Edit-Vote", "Location"} <= edits["202"]["headers"].keys()
    assert edits["202"]["links"]["GetReviewVote"]["operationId"] == "vote_session_get"


def test_rate_limited_operations_declare_quota_and_retry_headers(document: dict[str, Any]) -> None:
    for _path, _method, operation in _document_operations(document):
        responses = operation["responses"]
        if "429" in responses:
            for status, response in responses.items():
                assert {"RateLimit", "RateLimit-Policy"} <= response["headers"].keys()
                assert ("Retry-After" in response["headers"]) == (status == "429")


def test_domain_value_schemas_preserve_string_constraints_and_recursive_json(document: dict[str, Any]) -> None:
    schemas = document["components"]["schemas"]
    change_key = schemas["DraftChangeRequest"]["properties"]["idempotency_key"]
    assert change_key["type"] == "string"
    assert change_key["minLength"] == 8
    assert change_key["maxLength"] == 255
    variants = schemas["JSONValue"]["anyOf"]
    assert {variant["type"] for variant in variants} == {"null", "boolean", "number", "string", "array", "object"}
    assert next(variant for variant in variants if variant["type"] == "array")["items"] == {
        "$ref": "#/components/schemas/JSONValue"
    }
    assert next(variant for variant in variants if variant["type"] == "object")["additionalProperties"] == {
        "$ref": "#/components/schemas/JSONValue"
    }


def test_security_requirements_are_native_route_metadata(
    document: dict[str, Any], native_schema: dict[str, Any]
) -> None:
    for path, method, operation in _document_operations(document):
        assert native_schema["paths"][path][method]["security"] == operation["security"]
        assert "x-squid-security" not in operation


def test_validate_contract_rejects_missing_security_declaration() -> None:
    @get("/bare", operation_id="bare_get", opt=contract(cli=transport_only()), sync_to_thread=False)
    def bare() -> dict[str, str]:
        return {}

    with pytest.raises(ValueError, match="no declared contract"):
        validate_contract(Litestar(route_handlers=[bare]))


def test_validate_contract_checks_inherited_native_security() -> None:
    @post("/bare", operation_id="bare_post", opt=contract(cli=transport_only()), sync_to_thread=False)
    def bare() -> dict[str, str]:
        return {}

    app = Litestar(route_handlers=[Router(path="/", route_handlers=[bare], security=[WEB])])
    with pytest.raises(ValueError, match="unsafe method without CsrfToken"):
        validate_contract(app)


@pytest.mark.parametrize(
    "operation_id", ["submission_media_upload", "submission_schematic_upload", "submission_supplied_file_upload"]
)
def test_streaming_uploads_keep_native_security(native_schema: dict[str, Any], operation_id: str) -> None:
    operation = next(
        operation
        for _path, _method, operation in _document_operations(native_schema)
        if operation["operationId"] == operation_id
    )
    assert operation["security"] == [
        {"WebSession": [], "CsrfToken": []},
        {"DeviceSession": []},
        {"MinecraftPlayer": []},
    ]
