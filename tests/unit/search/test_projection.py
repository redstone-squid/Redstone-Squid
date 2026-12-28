"""Tests for the field values that builds, records and tags project."""

from dataclasses import replace
from decimal import Decimal
from unittest.mock import AsyncMock

from sqlalchemy.engine import IteratorResult
from sqlalchemy.engine.result import SimpleResultMetaData
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build, Extender
from squid.core.catalogue.domain.titles import StoredTitleTerm
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.search.application.results import RecordDocumentKey
from squid.core.search.domain import FieldValue
from squid.core.search.infrastructure.documents import SearchProjection
from squid.core.search.infrastructure.projection import (
    RecordHolderProjectionSource,
    RecordProjectionSource,
    SearchProjectionLoader,
    TagProjectionSource,
    build_record_projection,
    build_tag_projection,
    parse_projection_key,
)
from tests.support.catalogue import catalogue_name

_RECORD_ID = 61


def test_records_are_keyed_by_title_and_scope() -> None:
    assert RecordDocumentKey.parse(f"record:{_RECORD_ID}") == RecordDocumentKey(_RECORD_ID)
    assert RecordDocumentKey.parse(f"record:{_RECORD_ID}@7") == RecordDocumentKey(_RECORD_ID, 7)
    assert RecordDocumentKey.parse("result:1") is None
    assert RecordDocumentKey.parse("record:1@") is None
    assert parse_projection_key("record", f"record:{_RECORD_ID}") is None


def _record_source(**changes: object) -> RecordProjectionSource:
    source = RecordProjectionSource(
        record_id=_RECORD_ID,
        criterion="fastest",
        build_kind="door",
        category_id=3,
        category=CategoryIdentity(DoorShape("2x2", "Door", (20,)), (5,), edition="Bedrock"),
        catalogue_name=catalogue_name("Fastest 2x2 Door", "All-time"),
    )
    return replace(source, **changes)  # type: ignore[arg-type]


def test_search_indexes_the_chinese_title_without_repeating_its_labels() -> None:
    parts: list[StoredTitleTerm] = [
        {"section": "criterion", "value": "Fastest"},
        {"section": "size", "value": "2x2"},
        {"section": "orientation", "value": "Door"},
    ]
    projection = build_record_projection(_record_source(title_parts=parts))
    assert projection.title == "Fastest 2x2 Door"
    assert FieldValue("title", "最快2x2门", locale="zh-CN") in projection.values
    assert FieldValue("title", "最快", locale="zh-CN") not in projection.values
    assert projection.document_data["title_parts"] == parts


def test_ties_are_indexed_apart_from_holders() -> None:
    projection = build_record_projection(
        _record_source(tied_build_ids=(77,)), (RecordHolderProjectionSource(42, "Door", {}),)
    )

    assert FieldValue("tied", Decimal(77)) in projection.values
    assert not any(value.field == "holder" and value.value == "77" for value in projection.values)


def _tag_source(*, semantic_kind: str = "pattern", moderation_status: str = "approved") -> TagProjectionSource:
    return TagProjectionSource(
        tag_id=5,
        slug="full-lacing",
        display_name="Full Lacing",
        semantic_kind=semantic_kind,
        moderation_status=moderation_status,
        authority="official",
        value_type="none",
        query_name=None,
        aliases=("seamless",),
    )


def test_an_unapproved_tag_is_not_indexed() -> None:
    assert build_tag_projection(_tag_source(semantic_kind="pattern", moderation_status="pending")) is None


async def _project_build(build: Build) -> SearchProjection | None:
    session = AsyncMock(spec=AsyncSession)
    session.scalar.return_value = build
    metadata = SimpleResultMetaData(("value",))
    session.scalars.side_effect = lambda _: IteratorResult(metadata, iter(())).scalars()
    session.execute.side_effect = lambda _: IteratorResult(metadata, iter(()))
    return await SearchProjectionLoader(session).load("build", str(build.id))


async def test_build_projection_indexes_its_name_orientation_and_extender_fields() -> None:
    now = Instant.parse_iso("2026-11-16T12:00:00Z")
    build = Extender(orientation="Horizontal", extension_length=4, extender_type="Double", extension_time=6)
    build.id = 42
    build.display_name = "hidden piston extender"
    build.submission_status = BuildStatus.APPROVED
    build.submission_time = build.edited_time = now
    projection = await _project_build(build)

    assert projection is not None
    assert FieldValue("name", "hidden piston extender") in projection.values
    assert FieldValue("orientation", "Horizontal") in projection.values
    assert FieldValue("extender_length", Decimal(4)) in projection.values
    assert FieldValue("type", "Double") in projection.values
    assert FieldValue("extension_time", Decimal(6)) in projection.values
