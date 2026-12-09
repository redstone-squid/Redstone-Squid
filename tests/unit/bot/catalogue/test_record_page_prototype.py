"""Gallery prototype of page-scoped record selection inside one source batch."""

from functools import partial
from typing import override
from unittest.mock import AsyncMock

import pytest

import squid_ui as sl
import squid_ui.ext.discord as sd
import squid_ui_widgets as sp
from squid.bot.catalogue.record_display import record_result_line
from squid.bot.catalogue.rows import catalogue_row
from squid.core.pagination import Page
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.read_models import PublicRecordSummary
from squid.core.records.domain import RecordVersionShortcut
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import stage
from squid_ui.sources import LoadedBatch
from tests.support.catalogue import catalogue_name
from tests.unit.bot.catalogue.test_build_browse_state import _screen, _summary

pytestmark = pytest.mark.usefixtures("discord_screen_context")


class RecordPages(sp.Browser[PublicRecordSummary, ComponentsV2Target, sd.Request]):
    @override
    def _render_overview(
        self, loaded: LoadedBatch[PublicRecordSummary], *, status_text: sl.TextLike | None, retry: bool
    ) -> sl.DocumentLike[ComponentsV2Target, sd.Request]:
        items = loaded.batch.items
        if not items or status_text is not None or retry:
            return super()._render_overview(loaded, status_text=status_text, retry=retry)

        pages = []
        for start in range(0, len(items), 3):
            members = items[start : start + 3]
            rows = sl.bullets(
                *(
                    sl.bullet(catalogue_row(r.catalogue_name.inline, record_result_line(r)), key=self.identity(r))
                    for r in members
                ),
                key=f"rows-{start}",
            )
            picker = sl.choices(
                *(sl.choice(self.label(r), key=self.identity(r)) for r in members),
                key=f"pick-{start}",
                on_change=partial(self._selected, self.session.revision),
            )
            pages.append(sl.stack(rows, picker, key=f"slice-{start}").unbreakable())
        return sl.paginated(*pages, key="record-pages", title="Records", page_size=1)


async def test_record_pages_and_holder_return_share_one_fetch() -> None:
    records = AsyncMock(spec=PublicRecordQueryService)
    items = tuple(_summary(i, catalogue_name(f"Test door {i}")) for i in range(1, 8))
    records.list_page.return_value = Page(items=items, total=len(items), next=None, prev=None)
    screen = _screen(initial_id=None, records=records, initial_records=True)
    original = screen._records[RecordVersionShortcut.ALL_TIME]
    screen._records[RecordVersionShortcut.ALL_TIME] = RecordPages(
        original.session, key=original.key, label=original.label, detail=original.detail, title=original.title
    )

    async with stage(screen, owner=object()) as ui:

        def check_page(start: int) -> None:
            options = ui.control(f"pick-{start}").payload["options"]
            texts = "\n".join(ui.texts())
            visible = [r for r in items if r.catalogue_name.inline in texts]
            assert visible == list(items[start : start + 3])
            assert [o["value"] for o in options] == [str(r.record_id) for r in visible]

        async def step(direction: str) -> None:
            await ui.press(next(k for k in ui.root.snapshot().handler_keys if f"__cursor_{direction}." in k))

        check_page(0)
        await step("next")
        check_page(3)
        await ui.select("pick-3", ["5"])
        await ui.press("holder-7")
        assert "Build #7" in ui.texts()
        await ui.press("linked-build.back")
        assert "## Test door 5" in ui.texts()
        await ui.press("records.back")
        check_page(3)
        await step("next")
        check_page(6)
        await step("previous")
        check_page(3)
        records.list_page.assert_awaited_once()
