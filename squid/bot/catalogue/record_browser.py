"""Published records and links to their holder builds."""

from collections.abc import Awaitable, Callable

from discord.utils import format_dt

import squid_ui as sl
import squid_ui.ext.discord as sd
import squid_ui_widgets as sp
from squid.bot.catalogue.record_display import record_result_line, record_standings
from squid.bot.follows import follow_control
from squid.bot.ui import tr, truncate_display_text
from squid.core.actors import ActingContext
from squid.core.notifications.domain import SubscriptionKind, SubscriptionTarget
from squid.core.pagination import PageSelector
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.read_models import PublicRecordSummary, RecordListFilters, RecordListSort
from squid.core.records.domain.models import RecordVersionShortcut
from squid_i18n import Text, md_tr
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.sources import batch_fingerprint

CATALOGUE_PAGE_SIZE = 15
"""Rows per page in the catalogue's build, record, and search lists; viewers can change it."""


class RecordSource:
    capabilities = sl.sources.SourceCapabilities(
        backward=True,
        offsets=True,
        jumpable=True,
        count=sl.sources.CountPrecision.EXACT,
    )

    def __init__(self, records: PublicRecordQueryService, version_scope: RecordVersionShortcut) -> None:
        self._records = records
        self._version_scope = version_scope

    async def fetch(self, position: sl.sources.Position, fetch_size: int) -> sl.sources.Batch[PublicRecordSummary]:
        page = await self._records.list_page(
            selector=PageSelector(offset=position.offset),
            page_size=fetch_size,
            sort=RecordListSort.CATEGORY,
            filters=RecordListFilters(version_scopes=(self._version_scope,)),
            context=ActingContext.current(),
        )
        # This source exposes offset jumps; the service may return cursor links at offset zero.
        return sl.sources.Batch(
            sl.sources.Position(str(page.items[0].record_id) if page.items else None, position.offset),
            page.items,
            previous=sl.sources.Position(offset=max(0, position.offset - fetch_size))
            if page.prev is not None
            else None,
            next=sl.sources.Position(offset=position.offset + len(page.items)) if page.next is not None else None,
            item_count=page.total,
        )

    def fingerprint(self, batch: sl.sources.Batch[PublicRecordSummary]) -> str:
        return batch_fingerprint(batch.items, lambda record: str(record.record_id))


def _record_label(record: PublicRecordSummary) -> str:
    return truncate_display_text(record.catalogue_name.inline, 100)


def record_browser(
    records: PublicRecordQueryService,
    open_build: Callable[[int, sl.PressEvent], Awaitable[None]],
    *,
    version_scope: RecordVersionShortcut,
) -> sp.Browser[PublicRecordSummary, ComponentsV2Target, sd.Request]:
    """Keep the selected record available while its holder is opened in the catalogue."""

    def detail(record: PublicRecordSummary) -> sl.LayoutNode[ComponentsV2Target, sd.Request]:
        details: list[sl.LayoutNode[ComponentsV2Target, sd.Request]] = []
        if record.changed_at is not None:
            changed_at = format_dt(record.changed_at, style="R")
            details.append(sl.note(md_tr(t"record-browse-changed = Changed {changed_at}")))
        if record.refresh_pending:
            details.append(sl.note(tr(t"record-browse-pending = Newer inputs are waiting to be checked.")))
        return record_standings(
            record.catalogue_name.formal,
            record.criterion,
            record.holder_build_ids,
            open_build,
            build_kind=record.build_kind,
            release=record.release.name(record.edition) if record.release else None,
            details=(
                *details,
                sl.actions(
                    follow_control(
                        SubscriptionTarget(
                            SubscriptionKind.RECORD, record_id=record.record_id, record_scope=version_scope
                        )
                    ),
                    key="record-follow",
                    overflow="menu",
                ),
            ),
        )

    return sp.Browser(
        RecordSource(records, version_scope),
        key="records",
        identity=lambda record: str(record.record_id),
        label=_record_label,
        summary=lambda record: Text.join("\n", (record.catalogue_name.inline, record_result_line(record))),
        detail=detail,
        fetch_size=CATALOGUE_PAGE_SIZE,
        show_fetch_size=True,
        title=tr(t"record-browse-title = Records"),
        empty=tr(t"record-browse-empty = No published records are available."),
    )
