"""Deterministic audits for the canonical HTTP API contract."""

import json
from typing import Any

import httpx
import pytest
from litestar import Litestar, get

from squid import PROJECT_ROOT
from squid.api.app import create_api_app
from squid.api.capabilities import API_FEATURES
from squid.api.contract import contract, transport_only, validate_contract
from squid.api.errors import ProblemDetail
from squid.api.openapi import openapi_document

OPENAPI_DOCUMENT = PROJECT_ROOT / "contracts" / "openapi.json"
_HTTP_METHODS = ("get", "post", "put", "patch", "delete")


@pytest.fixture(scope="module")
def contract_app() -> Litestar:
    return create_api_app()


@pytest.fixture(scope="module")
def document(contract_app: Litestar) -> dict[str, Any]:
    return openapi_document(contract_app)


def _document_operations(document: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    """Return every (path, method, operation) triple for a schema-included HTTP operation."""
    return [
        (path, method, operation)
        for path, path_item in document["paths"].items()
        for method in _HTTP_METHODS
        if (operation := path_item.get(method)) is not None
    ]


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
                "/v1/permissions/changes/preview",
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
    for fixture in fixtures["operations"].values():
        assert fixture["success"]["status"] in {200, 201, 202, 204}
        assert fixture["problem"]["status"] >= 400
        problem = ProblemDetail.model_validate(fixture["problem"]["body"])
        assert problem.status == fixture["problem"]["status"]
        assert problem.code is not None


def test_validation_details_do_not_echo_submitted_values(client: httpx.Client) -> None:
    response = client.get("/v1/builds", params={"status": "private-submitted-value"})
    assert response.status_code == 422
    assert "private-submitted-value" not in json.dumps(response.json()["context"])


def test_validate_contract_rejects_missing_security_declaration() -> None:
    @get("/bare", operation_id="bare_get", opt=contract(cli=transport_only()), sync_to_thread=False)
    def bare() -> dict[str, str]:
        return {}

    with pytest.raises(ValueError, match="no declared contract"):
        validate_contract(Litestar(route_handlers=[bare]))
