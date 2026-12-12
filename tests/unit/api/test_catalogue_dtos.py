"""Public DTO projections preserve wire fields and omit storage metadata."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import create_autospec

import httpx
from litestar import Litestar, get
from litestar.di import Provide

from squid.api.security import ANONYMOUS
from squid.api.v1.browser_views import TagSummary
from squid.api.v1.search import list_search_fields
from squid.api.v1.tags import get_tag, list_tags
from squid.core.actors import current_acting_context
from squid.core.builds.domain.models import PublicBuildPreview
from squid.core.records.application.metrics import PatternExample
from squid.core.records.application.queries import PublicRecordQueryService
from squid.core.search.application import SearchService
from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY, FieldDefinition, FieldRegistry, FieldType
from squid.core.tags.application import TagService
from squid.core.tags.domain import (
    PatternGroup,
    RecordOperator,
    TagAuthority,
    TagModerationStatus,
    TagSemanticKind,
    TagValueType,
)
from squid.core.tags.models import TagApplicability, TagDefinition
from tests.support.litestar import asgi_transport


async def test_tag_dto_preserves_public_fields_and_decimal_precision() -> None:
    definition = TagDefinition(
        id=7,
        edition="Java",
        stable_key="height",
        display_name="Height",
        query_name="height",
        authority=TagAuthority.OFFICIAL,
        semantic_kind=TagSemanticKind.RESTRICTION,
        value_type=TagValueType.NUMERIC,
        restriction_type="size",
        record_operator=RecordOperator.AT_MOST,
        numeric_step=Decimal("0.0000000000000000001"),
        moderation_status=TagModerationStatus.APPROVED,
        created_by_account_id=123,
    )
    definition.slug = "height"
    definition.applicabilities.append(TagApplicability(build_kind="Door"))
    parent = TagDefinition(
        id=5,
        stable_key="size",
        display_name="Size",
        authority=TagAuthority.OFFICIAL,
        semantic_kind=TagSemanticKind.RESTRICTION,
        value_type=TagValueType.NONE,
        restriction_type="size",
        moderation_status=TagModerationStatus.APPROVED,
    )
    parent.slug = "size"
    definition.broader_tags.append(parent)
    tags = create_autospec(TagService, instance=True)
    tags.public_definitions.return_value = (definition,)
    tags.public_definition.return_value = definition
    records = create_autospec(PublicRecordQueryService, instance=True)
    dependencies = {
        "tags": Provide(lambda: tags, sync_to_thread=False),
        "public_records": Provide(lambda: records, sync_to_thread=False),
    }
    app = Litestar(
        [
            get("/tags", dependencies=dependencies)(list_tags.fn),
            get(
                "/tags/{tag_id:int}",
                dependencies={
                    **dependencies,
                    "caller": Provide(lambda: ANONYMOUS, sync_to_thread=False),
                    "application": Provide(lambda: SimpleNamespace(public_records=records), sync_to_thread=False),
                },
            )(get_tag.fn),
        ]
    )
    with current_acting_context.set(ANONYMOUS.context()):
        async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://test") as client:
            listing = await client.get("/tags")
            detail = await client.get("/tags/7")

    expected = {
        "id": 7,
        "edition": "Java",
        "slug": "height",
        "aliases": [],
        "build_count": 0,
        "record_count": 0,
        "key": "height",
        "name": "Height",
        "query_name": "height",
        "authority": "official",
        "kind": "restriction",
        "value_type": "numeric",
        "restriction_type": "size",
        "record_operator": "at_most",
        "canonical_unit": None,
        "display_unit": None,
        "numeric_step": "1E-19",
        "description": None,
        "group": None,
        "illustration": None,
        "example": None,
        "family": None,
        "applies_to": ["Door"],
        "broader": [5],
    }
    assert detail.status_code == listing.status_code == 200
    details: dict[str, object] = {**expected, "viewer": None, "rules_anchor": None, "revision": definition.revision}
    details["opposite_names"] = []
    details["broader"] = [{"id": 5, "slug": "size", "name": "Size"}]
    details["narrower"] = []
    assert detail.json() == details
    assert listing.json() == {"items": [expected], "total": 1, "next": None, "prev": None}
    schema = app.openapi_schema.to_schema()["components"]["schemas"]["TagDetail"]
    assert set(schema["properties"]) == set(details)


def test_official_restrictions_use_the_declared_description_and_family() -> None:
    def summary(authority: TagAuthority, key: str, name: str) -> TagSummary:
        definition = TagDefinition(
            id=1,
            stable_key=key,
            display_name=name,
            authority=authority,
            semantic_kind=TagSemanticKind.RESTRICTION,
            value_type=TagValueType.NONE,
            moderation_status=TagModerationStatus.APPROVED,
            description="Stored description.",
        )
        definition.slug = key.replace("_", "-")
        return TagSummary.from_definition(definition)

    seamless = summary(TagAuthority.OFFICIAL, "full_seamless", "Full Seamless")
    assert seamless.description is None
    assert seamless.family is not None
    assert (seamless.family.key, seamless.family.name) == ("seamless", "Seamless")

    entities = summary(TagAuthority.OFFICIAL, "no_entities", "No Entities")
    assert (
        entities.description == "no use of entities, except block entities, falling block entities and item entities."
    )

    for authority, key in [(TagAuthority.USER, "full_seamless"), (TagAuthority.OFFICIAL, "undeclared_restriction")]:
        stored = summary(authority, key, "Full Seamless")
        assert stored.description == "Stored description."
        assert stored.family is None


async def test_rules_pages_group_before_rank_and_batch_examples() -> None:
    tags = create_autospec(TagService, instance=True)
    records = create_autospec(PublicRecordQueryService, instance=True)
    rows = []
    for identity, key, group, rank in (
        (1, "z", PatternGroup.DOOR_BLOCK_ARRANGEMENT, 2),
        (2, "regular", PatternGroup.DOOR_BLOCK_ARRANGEMENT, 1),
        (3, "a", PatternGroup.HALLWAY_COMPOSITION, 0),
    ):
        tag = TagDefinition(
            id=identity,
            stable_key=key,
            display_name=key.title(),
            authority=TagAuthority.OFFICIAL,
            semantic_kind=TagSemanticKind.PATTERN,
            value_type=TagValueType.NONE,
            title_rank=rank,
            pattern_group=group,
            moderation_status=TagModerationStatus.APPROVED,
        )
        tag.slug = key
        rows.append(tag)
    tags.public_definitions.return_value = rows
    records.pattern_examples.return_value = {
        1: PatternExample(77, "Example door", PublicBuildPreview("image", "https://example.org/door.png"))
    }
    app = Litestar(
        [
            get(
                "/tags",
                dependencies={
                    "tags": Provide(lambda: tags, sync_to_thread=False),
                    "public_records": Provide(lambda: records, sync_to_thread=False),
                },
            )(list_tags.fn)
        ]
    )
    params = {"sort": "rules", "page_size": "2"}
    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://test") as client:
        first = (await client.get("/tags", params=params)).json()
        regular, example = first["items"]
        assert regular["id"] == 2
        assert regular["illustration"]["open"]
        assert regular["example"] is None
        assert example["id"] == 1
        assert example["illustration"] is None
        assert example["example"]["build_id"] == 77
        records.pattern_examples.assert_awaited_once_with([1])
        second = (await client.get("/tags", params={**params, "cursor": first["next"]["cursor"]})).json()
        assert [tag["id"] for tag in second["items"]] == [3]
        assert second["next"] is None
        previous = (await client.get("/tags", params={**params, "cursor": second["prev"]["cursor"]})).json()
        assert previous["items"] == first["items"]


async def test_search_fields_describe_syntax_without_storage_or_coercion_details() -> None:
    kind = DEFAULT_FIELD_REGISTRY.resolve("kind")
    assert kind is not None
    service = create_autospec(SearchService, instance=True)
    service.fields.return_value = FieldRegistry(
        [
            kind,
            FieldDefinition(
                name="height",
                value_type=FieldType.NUMBER,
                supports_range=True,
                supports_sort=True,
                aliases=("h",),
                storage_name="tag:42",
                unit_scales=(("block", Decimal(1)),),
                numeric_step=Decimal("0.5"),
                suggested_values=("private-hint",),
            ),
        ]
    )
    handler = get(
        "/fields",
        dependencies={"search_service": Provide(lambda: service, sync_to_thread=False)},
    )(list_search_fields.fn)
    app = Litestar([handler])
    with current_acting_context.set(ANONYMOUS.context()):
        async with httpx.AsyncClient(transport=asgi_transport(app), base_url="https://test") as client:
            response = await client.get("/fields")

    assert response.status_code == 200
    kind_entry, height = response.json()
    assert height == {
        "name": "height",
        "aliases": ["h"],
        "type": "number",
        "label": None,
        "group": "text",
        "unit": None,
        "scopes": ["builds"],
        "supports_range": True,
        "multi_valued": False,
        "supports_sort": True,
        "metric": False,
        "choices": None,
        "vocabulary": None,
        "examples": [],
    }
    assert kind_entry["vocabulary"] == "search_build_kind"
    assert kind_entry["choices"][0] == {"value": "door", "scopes": ["builds", "records"]}
    assert kind_entry["choices"][-1] == {"value": "other", "scopes": ["builds"]}
    schema = app.openapi_schema.to_schema()["components"]["schemas"]["SearchField"]
    assert set(schema["properties"]) == set(height)
