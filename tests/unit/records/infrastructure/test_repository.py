from unittest.mock import AsyncMock, Mock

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
from squid.core.records.infrastructure.queries import PostgresRecordQueries
from squid.core.records.models import RecordDefinition
from squid.core.tags.domain import TagSemanticKind


def test_fastest_holder_snapshot_includes_volume_and_timing() -> None:
    holder = Candidate(build_id=1, fixed_volume=80, timing_variants=(TimingVariant((10, None)),))

    assert fixed_metric_snapshot(RecordCriterion.FASTEST, holder) == {"volume": 80, "timing": [10, None]}


def test_title_definitions_persist_canonical_title_metadata() -> None:
    assert {"title", "subtitle", "title_diagnostics"} <= set(RecordDefinition.__table__.columns.keys())


async def test_list_filters_are_applied_to_both_rows_and_count() -> None:
    session = AsyncMock(spec=AsyncSession)
    slugs = Mock()
    slugs.all.return_value = []
    tags = Mock()
    tags.all.return_value = [(17, TagSemanticKind.RESTRICTION)]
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
