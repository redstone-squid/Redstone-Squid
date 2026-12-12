from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.pagination import PageSelector
from squid.core.records.application.measurements import fixed_metric_snapshot
from squid.core.records.application.read_models import RecordListFilters
from squid.core.records.application.standings import RecordStatus
from squid.core.records.domain import (
    BuildKind,
    Candidate,
    RecordCriterion,
    RecordVersionShortcut,
    TimingVariant,
)
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ExtenderShape, PatternShape
from squid.core.records.infrastructure.queries import PostgresRecordQueries
from squid.core.records.infrastructure.settings import RANKING_VERSION, TITLE_FORMAT_VERSION
from squid.core.records.models import RecordDefinition
from squid.core.records.timeline_models import RecordCategory
from squid.core.tags.domain import TagSemanticKind


def test_fastest_holder_snapshot_includes_volume_and_timing() -> None:
    holder = Candidate(build_id=1, fixed_volume=80, timing_variants=(TimingVariant((10, None)),))

    assert fixed_metric_snapshot(RecordCriterion.FASTEST, holder) == {"volume": 80, "timing": [10, None]}


@pytest.mark.parametrize(
    "shape",
    [
        DoorShape("2x3", "Door", (20,)),
        PatternShape((15,)),
        PatternShape((17,), (3, 2, 1)),
        DoorShape("2x3x4", "Skydoor"),
        DoorShape("Nonex3", "Door"),
        ExtenderShape(3, "Upward", (20,)),
        ExtenderShape(None, "Horizontal", type_names=("Regular",)),
    ],
)
def test_category_columns_round_trip(shape: DoorShape | ExtenderShape | PatternShape) -> None:
    category = CategoryIdentity(shape, (2, 4), ((4, "at_most", "3"),), "Bedrock")
    # `values` is typed for inserts, not the mapped constructor.
    assert RecordCategory(**RecordCategory.values(category)).identity == category  # type: ignore[bad-argument-type]
    assert category.without_restrictions() == CategoryIdentity(shape, edition="Bedrock")


def test_category_columns_split_fixed_door_openings() -> None:
    values = RecordCategory.values(CategoryIdentity(DoorShape("2x3x4", "Skydoor")))
    assert (values["door_width"], values["door_height"], values["door_depth"]) == (2, 3, 4)
    variable = RecordCategory.values(CategoryIdentity(DoorShape("Nonex3", "Door")))
    assert (variable["door_width"], variable["door_height"], variable["door_depth"]) == (None, None, None)


def test_title_definitions_persist_canonical_title_metadata() -> None:
    assert {"title", "subtitle", "title_diagnostics"} <= set(RecordDefinition.__table__.columns.keys())


def test_rules_versions_are_pinned() -> None:
    assert TITLE_FORMAT_VERSION == "7"
    assert RANKING_VERSION == "15"


async def test_list_filters_are_applied_to_both_rows_and_count() -> None:
    session = AsyncMock(spec=AsyncSession)
    slugs = Mock()
    slugs.tuples.return_value.all.return_value = []
    tags = Mock()
    tags.tuples.return_value.all.return_value = [(17, TagSemanticKind.RESTRICTION)]
    listing = Mock()
    listing.unique.return_value.all.return_value = []
    session.execute.side_effect = [slugs, tags, listing]
    session.scalar.return_value = 0
    session.scalars.return_value = [3]  # The up-to-date alias's target.
    repository = PostgresRecordQueries(lambda: session)
    filters = RecordListFilters(
        build_kinds=(BuildKind.DOOR,),
        version_scope=RecordVersionShortcut.UP_TO_DATE,
        statuses=(RecordStatus.UNRESOLVED,),
        tag_ids=(17,),
    )
    await repository.list_published_records(selector=PageSelector(offset=8), filters=filters, page_size=9)

    for statement in (session.execute.call_args.args[0], session.scalar.call_args.args[0]):
        sql = str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        assert "versions.id IN (3)" in sql
        assert "record_categories.build_kind IN ('door')" in sql
        assert "jsonb_array_length" in sql
        assert "tag_definitions.id = 17" in sql
        assert "tag_id = ANY (record_categories.type_ids)" in sql
        assert "tag_id = ANY (record_categories.restriction_ids)" in sql
