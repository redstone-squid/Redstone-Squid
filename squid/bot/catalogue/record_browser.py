"""Published records and links to their holder builds."""

from collections import Counter
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from discord.utils import format_dt

import squid_ui as sl
import squid_ui.ext.discord as sd
import squid_ui_widgets as sp
from squid.bot.catalogue import CATALOGUE_PAGE_SIZE, MAX_CATALOGUE_PAGE_SIZE
from squid.bot.catalogue.record_display import record_result_line, record_standings
from squid.bot.catalogue.rows import catalogue_row
from squid.bot.follows import follow_control
from squid.bot.ui import tr
from squid.core.notifications.domain import SubscriptionKind, SubscriptionTarget
from squid.core.pagination import PageSelector
from squid.core.records.application.read_models import PublicRecordSummary, RecordListFilters, RecordListSort
from squid.core.records.domain.models import RecordVersionShortcut
from squid_i18n import md_tr
from squid_reactivity import computed
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.sources import batch_fingerprint

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


class RecordSource:
    capabilities = sl.sources.SourceCapabilities(
        prefetch=True,
        backward=True,
        offsets=True,
        jumpable=True,
        count=sl.sources.CountPrecision.EXACT,
    )

    def __init__(self, client: RedstoneSquid, version_scope: RecordVersionShortcut) -> None:
        self._client = client
        self._version_scope = version_scope

    async def fetch(self, position: sl.sources.Position, fetch_size: int) -> sl.sources.Batch[PublicRecordSummary]:
        page = await self._client.current_application().public_records.list_page(
            selector=PageSelector(offset=position.offset),
            page_size=fetch_size,
            sort=RecordListSort.CATEGORY,
            filters=RecordListFilters(version_scope=self._version_scope),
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


class RecordSession(sp.BrowseSession[PublicRecordSummary]):
    @computed
    def labels(self) -> dict[int, str]:
        """Keep qualifiers visible and identify ambiguous names on this page."""
        if self.snapshot is None:
            return {}
        names = {r.record_id: r.catalogue_name.inline for r in self.snapshot.loaded.batch.items}
        labels = {key: self._compact(name, 100) for key, name in names.items()}
        counts = Counter(labels.values())
        for key, label in labels.items():
            if counts[label] > 1:
                prefix = f"#{key} "
                labels[key] = prefix + self._compact(names[key], 100 - len(prefix))
        return labels

    @staticmethod
    def _compact(name: str, limit: int) -> str:
        if len(name) <= limit:
            return name
        tail = limit // 2
        return name[: limit - tail - 1].rstrip() + "…" + name[-tail:].lstrip()

    def label(self, record: PublicRecordSummary) -> str:
        return self.labels[record.record_id]


def record_browser(
    client: RedstoneSquid,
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

    session = RecordSession(
        RecordSource(client, version_scope),
        identity=lambda record: str(record.record_id),
        fetch_size=CATALOGUE_PAGE_SIZE,
    )
    return sp.Browser(
        session,
        key="records",
        label=session.label,
        summary=lambda record: catalogue_row(session.label(record), record_result_line(record)),
        detail=detail,
        overflow=sp.PageOverflow.KEEP,
        maximum_fetch_size=MAX_CATALOGUE_PAGE_SIZE,
        show_fetch_size=True,
        title=tr(t"record-browse-title = Records"),
        empty=tr(t"record-browse-empty = No published records are available."),
    )
