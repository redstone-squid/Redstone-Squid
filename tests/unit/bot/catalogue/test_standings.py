"""Discord standings keep the selected category while inspecting a build."""

from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from squid.bot.catalogue.standings import HistoryScreen, Standings, StandingsScreen
from squid.core.builds.application import BuildQueryService
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.errors import BuildNotFoundError
from squid.core.builds.models import Door
from squid.core.records.application.metrics import MetricUnit, RecordHolderSummary, RecordMetric
from squid.core.records.application.preview import MetricDelta, PreviewGap, PreviewHolder, PreviewRecord, RecordPreview
from squid.core.records.application.read_models import PublicRecordDetail
from squid.core.records.application.standings import RecordHolderPeriod
from squid.core.records.domain import BuildKind, RecordCriterion, RecordFact, RecordRelease
from squid_ui.ext.discord.testing import stage
from tests.support.catalogue import catalogue_name
from tests.support.discord import serve
from tests.support.services import bot_application

pytestmark = pytest.mark.usefixtures("discord_screen_context")
NOW = datetime(2026, 1, 1, tzinfo=UTC)
HOLDER = PreviewHolder(7, catalogue_name("2x2 door"), "Swift", (MetricDelta("volume", "blocks", 51, 49, 2),))
ROW = PreviewRecord(
    10, "Java", catalogue_name("Smallest 2x2 door"), RecordCriterion.SMALLEST, None, "loses", (), (HOLDER,)
)


def _build(build_id: int, name: str) -> PublicBuildSummary:
    door = Door(id=build_id, submission_status=BuildStatus.APPROVED)
    return replace(
        PublicBuildSummary.from_build(door), given_name=name, volume=49, opening_time=7, version_spec="Java 1.21"
    )


async def test_compare_holder_and_another_build_without_losing_category() -> None:
    queries = AsyncMock(spec=BuildQueryService)
    queries.compare.side_effect = [
        (replace(_build(2, "Compact"), opening_time=5, timing_convention=TimingConvention.OLDEST), _build(7, "Swift")),
        BuildNotFoundError(42),
        (_build(2, "Compact"), _build(9, "Big")),
    ]
    first = replace(
        ROW,
        record_id=11,
        criterion=RecordCriterion.FIRST,
        catalogue_name=catalogue_name("First 2x2 door"),
        outcome="undecided",
        missing=(PreviewGap(RecordFact.COMPLETION_AT, ("completion",), 2),),
        current_holders=(),
    )
    preview = RecordPreview(1, NOW, (), (first, ROW), catalogue_name("2x2 door"))
    async with stage(StandingsScreen(preview, 2)) as ui:
        serve(ui._client, bot_application(build_queries=queries))
        assert "Missing \\#2" in "\n".join(ui.texts())
        await ui.select("category", ["1"])
        assert "51 blocks / 49 blocks (+2 blocks)" in "\n".join(ui.texts())
        assert ui.query('Button[custom_id="ui:/records/10/history"]').exists()
        await ui.press("compare-7")
        queries.compare.assert_awaited_once_with(2, 7)
        assert "Swift" in "\n".join(ui.texts())
        assert "7 gt / 7 gt" in "\n".join(ui.texts())
        for other in (42, 9):
            form = await ui.press("compare-id", expect="form")
            await form.submit({"id": other})
        queries.compare.assert_awaited_with(2, 9)
        assert "Big" in "\n".join(ui.texts())
        await ui.press("back")
        assert "Smallest 2x2 door" in "\n".join(ui.texts())


async def test_edit_moves_between_categories_and_lists_coholders() -> None:
    current = replace(
        ROW, previous_outcome="holds", current_holders=tuple(replace(HOLDER, build_id=i) for i in range(1, 8))
    )
    left = replace(ROW, catalogue_name=catalogue_name("First 2x2 door"), release=RecordRelease(4, 1, 21, 4))
    preview = RecordPreview(1, NOW, (), (current,) * 25, compared=True, left=(left,))
    async with stage(Standings(preview)) as ui:
        text = "\n".join(ui.texts())
        assert "Holds → Behind" in text
        assert "Holder \\#1" in text
        assert "Holder \\#6" in text
        assert text.count("51 blocks / 49 blocks") == 1
        await ui.press(next(key for key in ui.root.snapshot().handler_keys if "__cursor_next.category." in key))
        assert "Holds → Behind" in "\n".join(ui.texts())
        await ui.select("category", ["25"])
        assert "Leaves category" in "\n".join(ui.texts())
        assert ui.query('Button[custom_id="ui:/records/10/history?release_id=4"]').exists()
        await ui.press(selector='Button[label="Previous"]')
        await ui.select("category", ["0"])
        assert "Smallest 2x2 door" in "\n".join(ui.texts())


async def test_history_navigates_all_holder_periods_newest_first() -> None:
    old = RecordHolderSummary.from_build(_build(1, "Old"))
    builds = (_build(7, "Swift"), _build(8, "Compact"))
    periods = (
        RecordHolderPeriod((1,), datetime(2025, 1, 1, tzinfo=UTC), NOW, holders=(old,)),
        RecordHolderPeriod(
            (7, 8),
            NOW,
            None,
            {"volume": RecordMetric.render(49, MetricUnit.BLOCKS)},
            tuple(map(RecordHolderSummary.from_build, builds)),
        ),
    )
    detail = PublicRecordDetail(
        10, ROW.catalogue_name, BuildKind.DOOR, ROW.criterion, 22, "Java", None, builds, history=periods
    )
    async with stage(HistoryScreen(detail)) as ui:
        text = "\n".join(ui.texts())
        assert "\\#7 Swift\n\\#8 Compact" in text
        assert "49 blocks" in text
        assert "Java · All time" in text
        assert ui.control("newer").payload["disabled"]
        await ui.press("older")
        assert "\\#1 Old" in "\n".join(ui.texts())
        assert ui.control("older").payload["disabled"]
        await ui.press("newer")
        ui.control("history-holder-8")


async def test_coholder_picker_opens_a_comparison_and_returns_to_the_same_title() -> None:
    queries = AsyncMock(spec=BuildQueryService)
    queries.compare.return_value = (_build(2, "Compact"), _build(8, "Compact II"))
    row = replace(ROW, current_holders=(HOLDER, replace(HOLDER, build_id=8, given_name="Compact II")))
    async with stage(StandingsScreen(RecordPreview(1, NOW, (), (row,)), 2)) as ui:
        serve(ui._client, bot_application(build_queries=queries))
        await ui.select("holder-actions-0", ["compare-8"])
        queries.compare.assert_awaited_once_with(2, 8)
        await ui.press("back")
        assert "Smallest 2x2 door" in "\n".join(ui.texts())
