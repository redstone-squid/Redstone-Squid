"""Gallery experiment with variable-length visual pages over a record source."""

from collections.abc import Callable
from unittest.mock import AsyncMock

import pytest

import squid_ui as sl
import squid_ui_widgets as sp
from squid.bot.catalogue.record_browser import RecordSource
from squid.core.pagination import Page, PageAnchor
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.read_models import PublicRecordSummary
from squid.core.records.domain import RecordVersionShortcut
from squid_i18n import NEUTRAL, Localization, discord_text, resolve_text, tr
from squid_ui.ext.discord.testing import stage
from squid_ui.sources import Batch, CountPrecision, Position, SourceCapabilities
from tests.support.catalogue import catalogue_name
from tests.unit.bot.catalogue.test_build_browse_state import _screen, _summary

pytestmark = pytest.mark.usefixtures("discord_screen_context")


class RecordPages:
    """Expose visible slices of a reader's fetched batches to the existing Browser."""

    capabilities = SourceCapabilities(backward=True, offsets=True, count=CountPrecision.EXACT)

    def __init__(
        self,
        source: RecordSource,
        summary: Callable[[PublicRecordSummary], sl.TextLike],
        localization: Localization,
        *,
        batch_size: int,
        text_budget: int,
    ) -> None:
        self.source = source
        self.summary = summary
        self.localization = localization
        self.batch_size = batch_size
        self.text_budget = text_budget
        self.pages: dict[int, Batch[PublicRecordSummary]] = {}
        self.previous: dict[int, Position] = {}

    async def fetch(self, position: Position, fetch_size: int) -> Batch[PublicRecordSummary]:
        offset = position.offset
        if offset in self.pages:
            return self.pages[offset]

        batch = await self.source.fetch(position, self.batch_size)
        items = batch.items
        start = 0
        while start < len(items):
            end = start
            used = 0
            while end < min(start + fetch_size, len(items)):
                text = resolve_text(self.summary(items[end]), self.localization)
                cost = len(discord_text(text)) + 3  # Bullet prefix and newline.
                if end > start and used + cost > self.text_budget:
                    break
                used += cost
                end += 1
            here = Position(offset=batch.position.offset + start)
            following = Position(offset=batch.position.offset + end) if end < len(items) else batch.next
            self.pages[here.offset] = Batch(
                here, items[start:end], self.previous.get(here.offset), following, batch.item_count
            )
            if following is not None:
                self.previous[following.offset] = here
            start = end
        return self.pages[batch.position.offset] if items else batch


async def test_record_pages_and_holder_return_across_fetch_boundary() -> None:
    records = AsyncMock(spec=PublicRecordQueryService)
    items = tuple(
        _summary(i, catalogue_name(f"Test door {i}" + (" with a very long catalogue title" * 4 if i == 4 else "")))
        for i in range(1, 10)
    )
    records.list_page.side_effect = [
        Page(items=items[:7], total=9, next=PageAnchor(offset=7), prev=None),
        Page(items=items[7:], total=9, next=None, prev=PageAnchor(offset=0)),
    ]
    screen = _screen(initial_id=None, records=records, initial_records=True)
    original = screen._records[RecordVersionShortcut.ALL_TIME]
    assert isinstance(original.source, RecordSource)
    assert original.summary is not None
    pages = RecordPages(original.source, original.summary, NEUTRAL, batch_size=7, text_budget=90)
    screen._records[RecordVersionShortcut.ALL_TIME] = sp.Browser(
        pages,
        key=original.key,
        identity=original.identity,
        label=original.label,
        summary=original.summary,
        detail=original.detail,
        title=original.title,
    )

    async with stage(screen, owner=object()) as ui:

        def check_page(*ids: int) -> None:
            options = ui.control("records.open").payload["options"]
            texts = "\n".join(ui.texts())
            assert [r.record_id for r in items if r.catalogue_name.inline in texts] == list(ids)
            assert [o["value"] for o in options] == list(map(str, ids))
            ui.assert_within_limits()

        check_page(1, 2, 3)
        await ui.press("records.next")
        check_page(4)
        await ui.select("records.open", ["4"])
        await ui.press("holder-7")
        assert "Build #7" in ui.texts()
        await ui.press("linked-build.back")
        assert items[3].catalogue_name.formal.first_line in "\n".join(ui.texts())
        await ui.press("records.back")
        check_page(4)
        await ui.press("records.next")
        check_page(5, 6, 7)
        records.list_page.assert_awaited_once()
        await ui.press("records.next")
        check_page(8, 9)
        await ui.press("records.previous")
        check_page(5, 6, 7)
        await ui.press("records.next")
        check_page(8, 9)
        assert [call.kwargs["selector"].offset for call in records.list_page.await_args_list] == [0, 7]


async def test_translated_summary_changes_page_membership() -> None:
    items = tuple(_summary(i, catalogue_name(f"Door {i}")) for i in range(3))
    source = AsyncMock(spec=RecordSource)
    source.fetch.return_value = Batch(Position(), items, item_count=3)

    def summary(record: PublicRecordSummary) -> sl.TextLike:
        return tr(t"prototype-holder = Holder")

    english = RecordPages(source, summary, NEUTRAL, batch_size=3, text_budget=32)
    german = RecordPages(
        source,
        summary,
        Localization("de", ("prototype-holder = Aktueller Rekordhalter",)),
        batch_size=3,
        text_budget=32,
    )
    assert (await english.fetch(Position(), 10)).items == items
    assert (await german.fetch(Position(), 10)).items == items[:1]
