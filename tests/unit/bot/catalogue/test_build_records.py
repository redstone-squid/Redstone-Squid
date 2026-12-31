"""Discord results keep the selected category while inspecting a build."""

from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from squid.bot.catalogue.build_records import BuildRecords, BuildRecordsScreen, HistoryScreen
from squid.core.builds.application import BuildQueryService
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.errors import BuildNotFoundError
from squid.core.builds.models import Door
from squid.core.records.application.frontier_impact import FrontierImpact, FrontierRival
from squid.core.records.application.metrics import MetricUnit, RecordHolderSummary, RecordMetric
from squid.core.records.application.preview import MetricDelta, PreviewHolder, PreviewRecord, RecordPreview
from squid.core.records.application.read_models import PublicRecordDetail
from squid.core.records.application.results import RecordHolderPeriod
from squid.core.records.domain import RecordCriterion, RecordFact, RecordRelease
from squid.core.records.domain.frontier import FrontierPoint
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
        missing=(RecordFact.COMPLETION_AT,),
        current_holders=(),
    )
    preview = RecordPreview(1, NOW, (), (first, ROW), catalogue_name("2x2 door"))
    async with stage(BuildRecordsScreen(preview, 2)) as ui:
        serve(ui._client, bot_application(build_queries=queries))
        assert ui.has_text("Missing Completion date")
        await ui.select(["Smallest 2x2 door"])
        assert ui.has_text("51 blocks / 49 blocks (+2 blocks)")
        assert ui.is_visible(selector='Button[custom_id="ui:/records/10/history"]')
        await ui.press("Compare builds")
        queries.compare.assert_awaited_once_with(2, 7)
        assert ui.has_text("Swift")
        assert ui.has_text("7 gt / 7 gt")
        for other in (42, 9):
            form = await ui.press("Compare by ID", expect="form")
            await form.submit({"id": other})
        queries.compare.assert_awaited_with(2, 9)
        assert ui.has_text("Big")
        await ui.press("Back")
        assert ui.has_text("Smallest 2x2 door")
        assert not ui.is_visible("Back")


async def test_edit_moves_between_categories_and_lists_coholders() -> None:
    current = replace(
        ROW, previous_outcome="holds", current_holders=tuple(replace(HOLDER, build_id=i) for i in range(1, 8))
    )
    left = replace(ROW, catalogue_name=catalogue_name("First 2x2 door"), release=RecordRelease(4, 1, 21, 4))
    first = replace(current, catalogue_name=catalogue_name("Fastest 2x2 door"))
    preview = RecordPreview(1, NOW, (), (first, *(current,) * 24), compared=True, left=(left,))
    async with stage(BuildRecords(preview)) as ui:
        assert ui.has_text("Holds → Behind")
        assert ui.has_text("Holder \\#1")
        assert ui.has_text("Holder \\#6")
        assert sum(text.count("51 blocks / 49 blocks") for text in ui.texts()) == 1
        await ui.press([control for control in ui.controls() if control.name == "Next"][-1])
        assert ui.has_text("Holds → Behind")
        await ui.select(["First 2x2 door"])
        assert ui.has_text("Leaves category")
        assert ui.is_visible(selector='Button[custom_id="ui:/records/10/history?release_id=4"]')
        await ui.press(selector='Button[label="Previous"]')
        await ui.select(["Fastest 2x2 door"])
        assert ui.has_text("Fastest 2x2 door")


async def test_history_lists_every_holder_period_newest_first() -> None:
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
        10,
        ROW.catalogue_name,
        "Java",
        build_kind=BuildKind.DOOR,
        criterion=ROW.criterion,
        category_id=22,
        holder_builds=builds,
        history=periods,
    )
    async with stage(HistoryScreen(detail)) as ui:
        assert ui.has_text("\\#7 Swift\n\\#8 Compact")
        assert ui.has_text("49 blocks")
        assert ui.has_text("Java · All time")
        assert ui.has_text("\\#1 Old")
        assert ui.is_visible("Open build #8")
        assert ui.is_visible("Open build #1")


async def test_coholder_picker_opens_a_comparison_and_returns_to_the_same_title() -> None:
    queries = AsyncMock(spec=BuildQueryService)
    queries.compare.return_value = (_build(2, "Compact"), _build(8, "Compact II"))
    row = replace(ROW, current_holders=(HOLDER, replace(HOLDER, build_id=8, given_name="Compact II")))
    async with stage(BuildRecordsScreen(RecordPreview(1, NOW, (), (row,)), 2)) as ui:
        serve(ui._client, bot_application(build_queries=queries))
        await ui.select(["Compare with #8"])
        queries.compare.assert_awaited_once_with(2, 8)
        await ui.press("Back")
        assert ui.has_text("Smallest 2x2 door")


async def test_frontier_shows_the_points_around_the_build() -> None:
    frontier = FrontierImpact(
        (FrontierPoint(54, (42,), (9,), ()),),
        (
            FrontierRival("displaced", FrontierPoint(55, (60,), (7,), ())),
            FrontierRival("smaller", FrontierPoint(42, (None,), (8,), ()), RecordFact.OPENING),
        ),
        (RecordFact.OPENING,),
        is_new=True,
        ends=("fastest",),
    )
    holders = tuple(PreviewHolder(i, catalogue_name("3x3 door"), None, ()) for i in (7, 8))
    row = replace(ROW, criterion=RecordCriterion.FRONTIER, outcome="holds", current_holders=holders, frontier=frontier)
    async with stage(BuildRecords(RecordPreview(1, NOW, (), (row,)))) as ui:
        assert ui.has_text("New point: 54 blocks · 42 gt")
        assert ui.has_text("55 blocks · 60 gt")
        assert ui.has_text("Fastest on the frontier")
        assert ui.has_text("If it is 42 gt or less")
