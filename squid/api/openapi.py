"""Publish route metadata and shared definitions in the OpenAPI document.

Routes declare security through Litestar and CLI metadata through `contract()`.
This module adds shared security schemes, response headers, and each route's
explicit security declaration.
"""

from copy import deepcopy
from inspect import signature
from typing import Any, override

from litestar import Litestar, Request
from litestar._openapi.schema_generation.schema import SchemaCreator
from litestar.openapi.plugins import JsonRenderPlugin, SwaggerRenderPlugin
from litestar.openapi.spec import OpenAPIFormat, OpenAPIType, Schema
from litestar.plugins import OpenAPISchemaPlugin
from litestar.typing import FieldDefinition
from pydantic import BaseModel, TypeAdapter
from pydantic_core import to_jsonable_python
from whenever import Instant

from squid.api.contract import iter_contract_routes, validate_contract
from squid.api.errors import ProblemDetail, ValidationProblemDetail, responses
from squid.api.idempotency import IDEMPOTENCY_KEY_DESCRIPTION
from squid.api.pagination import ListResponse
from squid.api.v1.schemas.settings import RuntimeSettingsDetail, RuntimeSettingsPatch
from squid.api.v1.schemas.submissions import StoredDraftResponse
from squid.api.validation import ValidationContext
from squid.core.builds.domain.credits import Credit, CreditFields
from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.version_spec import VersionSpec
from squid.core.collections.listing_filters import ListingFilter
from squid.core.errors import JSONValue
from squid.core.snowflake import SNOWFLAKE_PATTERN, Snowflake
from squid.core.submissions.domain import (
    DRAFT_CHANGE_KEY_MAX_LENGTH,
    DRAFT_CHANGE_KEY_MIN_LENGTH,
    DRAFT_CHANGE_KEY_PATTERN,
    DraftChangeKey,
)
from squid.core.validation import FieldErrorCode

_HTTP_METHODS = ("get", "post", "put", "patch", "delete")
# Litestar's Schema objects cannot hold `x-` keys, so property extensions these models
# declare through json_schema_extra are copied in after rendering.
_EXTENDED_MODELS: tuple[type[BaseModel], ...] = (RuntimeSettingsDetail, RuntimeSettingsPatch)


def install_openapi_contract(app: Litestar) -> None:
    """Validate route declarations before publishing the HTTP contract."""
    validate_contract(app)
    for route, handler in iter_contract_routes(app):
        if route.path.startswith("/v1/"):
            errors = responses(400, 422, 429) if "page_size" in signature(handler.fn).parameters else responses(429)
            handler.responses = {**errors, **(handler.responses or {})}


def openapi_document(app: Litestar) -> dict[str, Any]:
    """Render Litestar's schema with the application-owned security and CLI contract."""
    # Resolve deferred nested types before Litestar builds its registry; otherwise a
    # cold export differs from a process that has already serialized a draft.
    StoredDraftResponse.model_json_schema()
    return _contract_document(app, app.openapi_schema.to_schema())


def _contract_document(app: Litestar, schema: dict[str, Any]) -> dict[str, Any]:
    document = to_jsonable_python(schema)
    operations = {
        operation["operationId"]: operation
        for path_item in document["paths"].values()
        for method, operation in path_item.items()
        if method in _HTTP_METHODS
    }
    for _route, handler in iter_contract_routes(app):
        operation = operations.get(handler.operation_id)
        if operation is None:
            continue
        if handler.response_class is ListResponse:
            operation.setdefault("parameters", []).append(
                {
                    "name": "If-None-Match",
                    "in": "header",
                    "required": False,
                    "schema": {"type": "string"},
                }
            )
            operation["responses"]["200"].setdefault("headers", {})["ETag"] = {
                "description": "Validator for the current cacheable page.",
                "schema": {"type": "string"},
            }
            operation["responses"]["304"] = {"description": "The cached page is current."}
        extra = deepcopy(handler.opt)
        for status, response in extra.pop("responses", {}).items():
            operation.setdefault("responses", {}).setdefault(str(status), {}).update(response)
        operation.update(extra)
        hook = handler.resolve_before_request()
        hook_name = getattr(getattr(hook, "func", hook), "__name__", "")
        if hook_name in {"reserve_idempotent_before_request", "reserve_edit_before_request"}:
            operation.setdefault("parameters", []).append(
                {
                    "name": "Idempotency-Key",
                    "in": "header",
                    "required": False,
                    "schema": {
                        "type": ["string", "null"],
                        "minLength": 1,
                        "maxLength": 255,
                        "pattern": r"^[\x21-\x7e]+$",
                    },
                    "description": IDEMPOTENCY_KEY_DESCRIPTION,
                }
            )
    _postprocess(document)
    return document


def _postprocess(document: dict[str, Any]) -> None:
    components = document.setdefault("components", {})
    components["securitySchemes"] = {
        "ApiCredential": {
            "type": "apiKey",
            "in": "header",
            "name": "Authorization",
            "description": "Send the issued service key as Authorization: Bearer sq_<key_id>_<secret>.",
        },
        "WebSession": {"type": "apiKey", "in": "cookie", "name": "__Host-squid_session"},
        "CsrfToken": {"type": "apiKey", "in": "header", "name": "CSRF-Token"},
        "DeviceSession": {"type": "http", "scheme": "bearer", "bearerFormat": "Squid CLI session"},
        "MinecraftPlayer": {"type": "http", "scheme": "bearer", "bearerFormat": "Squid player grant"},
        "PaperInstallationId": {"type": "apiKey", "in": "header", "name": "Squid-Installation-ID"},
        "PaperInstallationSecret": {"type": "apiKey", "in": "header", "name": "Squid-Installation-Secret"},
    }
    components["headers"] = {
        "RequestId": {
            "description": "Correlation id for this request; an echo of a valid inbound Request-Id when supplied.",
            "schema": {"type": "string", "pattern": "^[A-Za-z0-9._-]{8,128}$"},
        },
        "EditETag": {
            "description": "Current build revision. Send unchanged in If-Match for a conditional edit.",
            "schema": {"type": "string"},
            "required": True,
        },
        "RateLimit": {
            "description": "Active quotas, remaining requests (r), and seconds to reset (t).",
            "schema": {"type": "string"},
            "example": '"ip";r=9;t=60',
        },
        "RateLimitPolicy": {
            "description": "Quota sizes (q) and window lengths in seconds (w).",
            "schema": {"type": "string"},
            "example": '"ip";q=10;w=60',
        },
        "RetryAfter": {
            "description": "Seconds to wait before retrying a throttled request.",
            "schema": {"type": "integer", "minimum": 0},
        },
    }
    _install_validation_errors(document)
    schemas = components.setdefault("schemas", {})
    # Litestar describes a Pydantic root model as an object with a "root" property.
    # The HTTP body is the union itself. Its query shapes reject additional fields.
    schemas["PublishedRecordLookup"] = schemas["PublishedRecordLookup"]["properties"]["root"]
    for name in ("DoorPointQuery", "DoorRecordQuery", "ReadyResponse", "NotReadyResponse"):
        schemas[name]["additionalProperties"] = False
    # Use the response schema so defaulted discriminators are required on the wire.
    context = ValidationContext.model_json_schema(mode="serialization", ref_template="#/components/schemas/{model}")
    schemas.update(context.pop("$defs", {}))
    validation_problem = ValidationProblemDetail.model_json_schema(
        mode="serialization", ref_template="#/components/schemas/{model}"
    )
    validation_problem.pop("$defs", None)
    schemas["ValidationProblemDetail"] = validation_problem
    schemas["ValidationContext"] = context
    schemas["FieldErrorCode"] = TypeAdapter(FieldErrorCode).json_schema()
    # Saved filters come back whole, so clients can rebuild a listing without repeating its defaults.
    listing = TypeAdapter(ListingFilter).json_schema(mode="serialization", ref_template="#/components/schemas/{model}")
    for name in ("BuildsFilter", "RecordsFilter", "MeasurementRange"):
        schemas[name] = listing["$defs"][name]
    # Litestar emits the ellipsis in tuple[T, ...] as a second, unconstrained
    # item type. Publish the actual element types of the expansion collections.
    # Use the wire alias "from" and omit empty range lists.
    spec = VersionSpec.model_json_schema(mode="serialization", ref_template="#/components/schemas/{model}")
    schemas.update(spec.pop("$defs"))
    schemas["VersionSpec"] = spec
    expansion = ExpansionFormulas.model_json_schema(ref_template="#/components/schemas/{model}")
    for name, prop in expansion["properties"].items():
        if "items" in prop:
            schemas["ExpansionFormulas"]["properties"][name]["items"] = prop["items"]
    for model in _EXTENDED_MODELS:
        rendered = schemas[model.__name__]["properties"]
        for name, prop in model.model_json_schema()["properties"].items():
            rendered[name].update({key: value for key, value in prop.items() if key.startswith("x-")})
    _install_response_headers(document)


def _install_response_headers(document: dict[str, Any]) -> None:
    """Declare correlation and quota headers on the operations that use them."""
    for path_item in document["paths"].values():
        for method, operation in path_item.items():
            if method not in _HTTP_METHODS:
                continue
            for status, response in operation["responses"].items():
                # Litestar resolves declared headers as a frozenset.
                headers = dict(sorted(response.get("headers", {}).items()))
                headers["Request-Id"] = {"$ref": "#/components/headers/RequestId"}
                if "429" in operation["responses"]:
                    headers["RateLimit"] = {"$ref": "#/components/headers/RateLimit"}
                    headers["RateLimit-Policy"] = {"$ref": "#/components/headers/RateLimitPolicy"}
                if status == "429":
                    headers["Retry-After"] = {"$ref": "#/components/headers/RetryAfter"}
                response["headers"] = headers


def _install_validation_errors(document: dict[str, Any]) -> None:
    """Describe the 422 problem renderer instead of Litestar's default 400 body."""
    for path_item in document["paths"].values():
        for method, operation in path_item.items():
            if method not in _HTTP_METHODS:
                continue
            if operation.get("operationId") == "submission_finalization_start":
                # Litestar marks every request body required, including this optional edit comment.
                operation["requestBody"]["required"] = False
            responses = operation["responses"]
            default = responses.get("400", {})
            schema = default.get("content", {}).get("application/json", {}).get("schema", {})
            if schema.get("description") == "Validation Exception":
                responses.pop("400")
            elif not operation.get("parameters") and not operation.get("requestBody"):
                continue
            responses.setdefault(
                "422",
                {
                    "description": "Unprocessable Entity",
                    "content": {
                        "application/problem+json": {"schema": {"$ref": "#/components/schemas/ValidationProblemDetail"}}
                    },
                },
            )
            components = document.setdefault("components", {}).setdefault("schemas", {})
            if "ProblemDetail" not in components:
                problem = ProblemDetail.model_json_schema(ref_template="#/components/schemas/{model}")
                components.update(problem.pop("$defs", {}))
                components["ProblemDetail"] = problem


class ApplicationValueSchemaPlugin(OpenAPISchemaPlugin):
    """Describe recursive JSON, credits, and validated domain strings without expanding aliases."""

    @override
    def is_plugin_supported_field(self, field_definition: FieldDefinition) -> bool:
        # Litestar unwraps type aliases before asking, and only `raw` keeps their metadata.
        return (
            field_definition.annotation == JSONValue.__value__
            or field_definition.raw == Snowflake.__value__
            or field_definition.annotation in (DraftChangeKey, Instant, Credit)
        )

    @override
    def to_openapi_schema(self, field_definition: FieldDefinition, schema_creator: SchemaCreator) -> Schema:
        if field_definition.annotation is Credit:
            # Credits travel as `Credit.to_json`, not as the nested dataclass.
            credit = schema_creator.for_field_definition(FieldDefinition.from_annotation(CreditFields))
            return credit if isinstance(credit, Schema) else Schema(all_of=[credit])
        if field_definition.annotation is Instant:
            return Schema(type=OpenAPIType.STRING, format=OpenAPIFormat.DATE_TIME)
        if field_definition.raw == Snowflake.__value__:
            return Schema(type=OpenAPIType.STRING, pattern=SNOWFLAKE_PATTERN)
        if field_definition.annotation is DraftChangeKey:
            return Schema(
                type=OpenAPIType.STRING,
                min_length=DRAFT_CHANGE_KEY_MIN_LENGTH,
                max_length=DRAFT_CHANGE_KEY_MAX_LENGTH,
                pattern=DRAFT_CHANGE_KEY_PATTERN,
            )
        alias = FieldDefinition.from_annotation(JSONValue)
        registry = schema_creator.schema_registry
        schema = registry.get_schema_for_field_definition(alias)
        reference = registry.get_reference_for_field_definition(alias)
        assert reference is not None
        schema.any_of = [
            Schema(type=OpenAPIType.NULL),
            Schema(type=OpenAPIType.BOOLEAN),
            Schema(type=OpenAPIType.NUMBER),
            Schema(type=OpenAPIType.STRING),
            Schema(type=OpenAPIType.ARRAY, items=reference),
            Schema(type=OpenAPIType.OBJECT, additional_properties=reference),
        ]
        return Schema(all_of=[reference])


class ContractJsonRenderPlugin(JsonRenderPlugin):
    """Serve the same security, CLI, and response contract as the exported document."""

    @override
    def render(self, request: Request, openapi_schema: dict[str, Any]) -> bytes:
        return super().render(request, _contract_document(request.app, openapi_schema))


class ContractSwaggerRenderPlugin(SwaggerRenderPlugin):
    """Display the application contract in Swagger's embedded schema."""

    @override
    def render(self, request: Request, openapi_schema: dict[str, Any]) -> bytes:
        return super().render(request, _contract_document(request.app, openapi_schema))
