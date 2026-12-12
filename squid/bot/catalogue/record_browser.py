"""Published records and links to their holder builds."""

from collections import Counter
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, override

from discord.utils import format_dt

import squid_ui as sl
import squid_ui.ext.discord as sd
import squid_ui_widgets as sp
from squid.bot.catalogue import CATALOGUE_PAGE_SIZE, MAX_CATALOGUE_PAGE_SIZE
from squid.bot.catalogue.record_display import record_result_line, record_standings
from squid.bot.catalogue.rows import catalogue_row
from squid.bot.catalogue.standings import history_action
from squid.bot.follows import follow_control
from squid.bot.ui import tr
from squid.core.notifications.domain import SubscriptionKind, SubscriptionTarget
from squid.core.pagination import PageSelector
from squid.core.records.application.read_models import PublicRecordSummary, RecordListFilters, RecordListSort
from squid.core.records.domain.models import RecordVersionShortcut
from squid_i18n import md_tr
from squid_reactivity import computed
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


class RecordSource(sl.sources.OffsetSource[PublicRecordSummary]):
    def __init__(self, client: RedstoneSquid, version_scope: RecordVersionShortcut) -> None:
        self._client = client
        self._filters = RecordListFilters(version_scope=version_scope)

    async def locate(
        self, key: str, identity: Callable[[PublicRecordSummary], str], size: int
    ) -> sl.sources.Position | None:
        offset = await self._client.current_application().public_records.catalogue_offset(
            int(key), filters=self._filters
        )
        return None if offset is None else sl.sources.Position(offset=offset // size * size)

    @override
    async def read(self, offset: int, limit: int) -> sl.sources.Slice[PublicRecordSummary]:
        page = await self._client.current_application().public_records.list_page(
            selector=PageSelector(offset=offset),
            page_size=limit,
            sort=RecordListSort.CATEGORY,
            filters=self._filters,
        )
        return sl.sources.Slice(page.items, page.total)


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
        if record.metrics or record.holders:
            details.append(sl.paragraph(record_result_line(record)).truncate())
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
                    history_action(record.record_id, record.release),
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
        pagination=sl.pages.numbered(size=CATALOGUE_PAGE_SIZE, adjustable=True, maximum=MAX_CATALOGUE_PAGE_SIZE),
    )
    return sp.Browser(
        session,
        key="records",
        label=session.label,
        summary=lambda record: catalogue_row(session.label(record), record_result_line(record)),
        detail=detail,
        overflow=sp.PageOverflow.KEEP,
        title=tr(t"record-browse-title = Records"),
        empty=tr(t"record-browse-empty = No published records are available."),
    )
