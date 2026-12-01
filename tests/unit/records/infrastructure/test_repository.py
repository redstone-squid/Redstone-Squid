from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import CheckConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.builds.models import DoorBuild, ExtenderBuild
from squid.core.pagination import PageSelector
from squid.core.records.application.measurements import fixed_metric_snapshot
from squid.core.records.application.models import RecordListFilters, RecordStatus
from squid.core.records.domain import (
    BuildKind,
    Candidate,
    RecordCriterion,
    TimingVariant,
    VersionScope,
)
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ExtenderShape
from squid.core.records.infrastructure.repository import (
    CALCULATOR_VERSION,
    FORMATTER_VERSION,
    PostgresRecordRepository,
    _gap_from_row,
    door_candidate,
    extender_candidate,
)
from squid.core.records.models import (
    MaterializationSource,
    Record,
    RecordDefinition,
    RecordResult,
)
from tests.support.schema import model_table


def test_fastest_holder_snapshot_includes_volume_and_timing() -> None:
    holder = Candidate(build_id=1, fixed_volume=80, timing_variants=(TimingVariant((10, None)),))

    assert fixed_metric_snapshot(RecordCriterion.FASTEST, holder) == {"volume": 80, "timing": [10, None]}


@pytest.mark.parametrize(
    ("shape", "fields"),
    [
        (DoorShape("2x3", "Door", (20,)), "door:door|2x3|t[20]|Door"),
        (DoorShape("2x3x4", "Skydoor"), "door:door|2x3x4|t[]|Skydoor"),
        (DoorShape("Nonex3", "Door"), "door:door|Nonex3|t[]|Door"),
        (ExtenderShape(3, "Upward", (20,)), "extender:extender|Upward|3|t[20]"),
        (ExtenderShape(3, "Horizontal", type_names=("Regular",)), "extender:extender|Horizontal|3|t[Regular]"),
    ],
)
def test_requested_category_key_round_trips(shape: DoorShape | ExtenderShape, fields: str) -> None:
    category = CategoryIdentity(shape, (2, 4), ((4, "at_most", "3"),), "Bedrock")
    assert category.key == f"{fields}:r[2,4]:p[4:at_most:3]:bedrock"
    assert CategoryIdentity.from_key(category.key) == category
    assert category.without_restrictions() == CategoryIdentity(shape, edition="Bedrock")


def test_requested_category_parser_ignores_malformed_legacy_key() -> None:
    assert CategoryIdentity.from_key("not-a-record-category") is None


def test_gap_rows_carry_the_definition_title() -> None:
    definition = RecordDefinition(
        record_id=1,
        rules_revision_id=1,
        first_line="Fastest 2x2 Door",
        second_line="All-time",
        inline_name="Fastest 2x2 Door (All-time)",
        materialization_source=MaterializationSource.EAGER,
    )
    definition.record = Record(
        criterion=RecordCriterion.FASTEST,
        build_kind=BuildKind.DOOR,
        version_scope=VersionScope.ALL_TIME,
        category_key="door:door|2x2|t[20]|Door:r[]:p[]",
    )
    definition.id = 5
    result = RecordResult(
        record_id=definition.record_id,
        run_id=1,
        definition_id=5,
        fingerprint="",
        gap_reasons={"missing": [{"build_id": 4, "field": "closing"}]},
    )

    gap = _gap_from_row(definition, result)

    assert gap.record_id == 1
    assert gap.catalogue_name.formal.first_line == "Fastest 2x2 Door"
    assert gap.catalogue_name.formal.second_line == "All-time"
    assert gap.build_ids == (4,)
    assert gap.fields == ("closing",)


def test_title_definitions_persist_canonical_title_metadata() -> None:
    assert {"title", "subtitle", "title_diagnostics"} <= set(RecordDefinition.__table__.columns.keys())


def test_title_definitions_allow_every_base_title() -> None:
    table = model_table(Record)
    constraint = next(
        constraint
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint) and constraint.name == "record_titles_base_title_check"
    )

    assert all(criterion.value in str(constraint.sqltext) for criterion in RecordCriterion)


def test_rules_versions_are_pinned() -> None:
    assert FORMATTER_VERSION == "4"
    assert CALCULATOR_VERSION == "13"


async def test_list_filters_are_applied_to_both_rows_and_count() -> None:
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = Mock(unique=Mock(return_value=Mock(all=Mock(return_value=[]))))
    session.scalar.return_value = 0
    repository = PostgresRecordRepository(lambda: session)
    filters = RecordListFilters(
        build_kinds=(BuildKind.DOOR,),
        version_scopes=(VersionScope.UP_TO_DATE,),
        statuses=(RecordStatus.UNRESOLVED,),
        tag_ids=(17,),
    )
    await repository.list_published_records(selector=PageSelector(offset=8), filters=filters, page_size=9)

    for statement in (session.execute.call_args.args[0], session.scalar.call_args.args[0]):
        sql = str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        assert "record_titles.version_scope = 'up_to_date'" in sql
        assert "record_titles.build_kind = 'door'" in sql
        assert "jsonb_array_length" in sql
        assert "title_definition_tags.tag_id = 17" in sql
        assert "(,[0-9]+)*" in sql


def test_an_extender_without_measured_variants_competes_on_its_own_timings() -> None:
    extender = ExtenderBuild(id=1, orientation="Upward", extension_length=3, extension_time=4, retraction_time=6)

    candidate = extender_candidate(extender, (), bedrock=frozenset())
    measured = extender_candidate(extender, (TimingVariant((1, 2, None, None)),), bedrock=frozenset())

    assert candidate is not None
    assert measured is not None
    assert candidate.candidate.timing_variants == (TimingVariant((6, 4, None, None)),)
    assert measured.candidate.timing_variants == (TimingVariant((1, 2, None, None)),)


@pytest.mark.parametrize(
    ("width", "depth", "volume", "minimum"), [(1, None, None, 7), (None, 1, None, None), (1, 2, 14, None)]
)
def test_physical_depth_is_independent_of_opening_depth(
    width: int | None, depth: int | None, volume: int | None, minimum: int | None
) -> None:
    door = DoorBuild(id=1, orientation="Door", door_width=3, door_height=3, width=width, height=7, depth=depth)
    extender = ExtenderBuild(id=2, orientation="Upward", extension_length=3, width=width, height=7, depth=depth)
    source = door_candidate(door, (), bedrock=frozenset())
    extension = extender_candidate(extender, (), bedrock=frozenset())

    assert source.door_opening == (3, 3, 1)
    assert extension is not None
    for candidate in (source.candidate, extension.candidate):
        assert candidate.fixed_volume == volume
        assert candidate.minimum_volume == minimum


def test_server_name_does_not_qualify_a_build_for_an_edition() -> None:
    door = DoorBuild(id=1, orientation="Door", door_width=2, door_height=2, version_spec="server:bedrock-lab:Java 1.21")
    assert door_candidate(door, (), bedrock=frozenset()).editions == {"Java"}
