"""Fixed record pages keep catalogue rows and selectable records together."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

import squid_ui.ext.discord as sd
from squid.bot.catalogue.records import RecordsScreen
from squid.bot.ui import HOST_DEFAULTS
from squid.core.builds.application.queries import PublicBuildCreator
from squid.core.i18n import localization_for
from squid.core.pagination import Page, PageAnchor, PageSelector
from squid.core.permissions.domain.catalogue import RECORD_ENTRY_INSPECT
from squid.core.records.application import PublicRecordQueryService, RecordService
from squid.core.records.application.metrics import RecordHolderSummary
from squid.core.records.application.read_models import PublicRecordSummary
from squid_ui.ext.discord.testing import stage
from tests.support.catalogue import catalogue_name
from tests.support.discord import FakeClient
from tests.support.grants import grants
from tests.support.services import bot_application
from tests.unit.bot.catalogue.test_build_browse_state import _screen, _summary

pytestmark = pytest.mark.usefixtures("discord_screen_context")


@pytest.mark.parametrize(("size", "locale"), [(15, "en"), (25, "zh-CN")])
async def test_long_record_names_and_holder_return_on_page_two(size: int, locale: str) -> None:
    records = AsyncMock(spec=PublicRecordQueryService)
    name = "Smallest " + "Observerless " * 9 + "2x2 Door"
    items = tuple(
        _summary(i, catalogue_name(name, ("Directional", "Locational")[i % 2]), holders=(7, 9))
        for i in range(1, size * 2 + 1)
    )

    # One very long credit line must yield to the record label without losing a row.
    creators = tuple(PublicBuildCreator(f"Redstone contributor {i}", None) for i in range(250))
    holder = RecordHolderSummary(7, catalogue_name("Door"), creators, None)
    items = (*items[:-1], replace(items[-1], holder_build_ids=(7,), holders=(holder,)))

    async def list_page(*, selector: PageSelector, page_size: int, **kwargs: object) -> Page[PublicRecordSummary]:
        offset = selector.offset or 0
        return Page(
            items=items[offset : offset + page_size],
            total=len(items),
            prev=PageAnchor(offset=max(0, offset - page_size)) if offset else None,
            next=PageAnchor(offset=offset + page_size) if offset + page_size < len(items) else None,
        )

    records.list_page.side_effect = list_page
    tools = RecordsScreen(
        FakeClient.serving(bot_application(records=AsyncMock(spec=RecordService))), grants=grants(RECORD_ENTRY_INSPECT)
    )
    screen = _screen(initial_id=None, records=records, initial_records=True, record_tools=tools)
    config = sd.Config(defaults=HOST_DEFAULTS, localization=AsyncMock(return_value=localization_for(locale)))
    async with stage(screen, owner=object(), config=config) as ui:
        form = await ui.press("records.seek.jump", expect="form")
        await form.submit({"page": 2, "fetch_size": size})
        assert records.list_page.await_count == 2
        assert ui.control("records.seek.jump").payload["label"] == "2 / 2"
        text = "\n".join(ui.texts())
        assert "Redstone contributor" not in text
        ui.control("record-tools")
        options = ui.control("records.open").payload["options"]
        assert [o["value"] for o in options] == [str(r.record_id) for r in items[size:]]
        for option, record in zip(options, items[size:], strict=True):
            label = option["label"]
            assert label.startswith(f"#{record.record_id} ")
            assert label.endswith(f"({record.catalogue_name.formal.second_line})")
            assert label in text

        calls = records.list_page.await_count
        await ui.select("records.open", [options[1]["value"]])
        await ui.press("holder-7")
        await ui.press("linked-build.back")
        assert items[size + 1].catalogue_name.formal.first_line in "\n".join(ui.texts())
        await ui.press("records.back")
        assert ui.control("records.open").payload["options"] == options
        assert "\n".join(ui.texts()) == text
        await ui.select("records.open", [options[0]["value"]])
        assert records.list_page.await_count == calls

        browser = screen._record_browser
        assert browser is not None
        records.catalogue_offset.return_value = 3
        browser.session.reveal(str(items[3].record_id))
        assert browser.session.operation is not None
        await browser.session.operation
        await ui.root.refresh()
        records.catalogue_offset.assert_awaited_once_with(
            items[3].record_id, filters=records.list_page.await_args.kwargs["filters"]
        )
        assert records.list_page.await_count == calls + 1
        assert ui.control("records.seek.jump").label == "1 / 2"
        assert ui.control("records.open").payload["options"][3]["value"] == str(items[3].record_id)
