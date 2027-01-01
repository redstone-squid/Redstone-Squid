"""Published records and links to their holder builds."""

from collections import Counter
from collections.abc import Callable
from typing import TYPE_CHECKING, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.catalogue import CATALOGUE_PAGE_SIZE, MAX_CATALOGUE_PAGE_SIZE
from squid.bot.catalogue.build_records import history_action
from squid.bot.catalogue.build_review import HolderReview
from squid.bot.catalogue.record_display import BuildOpener, RecordResults, record_result_line
from squid.bot.catalogue.rows import catalogue_row
from squid.bot.follows import follow_control
from squid.bot.routes import AppNode, AppRequest
from squid.bot.ui import tr
from squid.core.notifications.domain import SubscriptionKind, SubscriptionTarget
from squid.core.pagination import PageSelector
from squid.core.records.application.read_models import PublicRecordSummary, RecordListFilters, RecordListSort
from squid.core.records.domain.models import RecordCriterion
from squid_i18n import Text, md_tr, timestamp_text
from squid_reactivity import computed
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


class RecordSource(ui.sources.OffsetSource[PublicRecordSummary]):
    def __init__(self, client: RedstoneSquid, filters: RecordListFilters, sort: RecordListSort) -> None:
        self._client = client
        self._filters = filters
        self._sort = sort

    async def locate(
        self, key: str, identity: Callable[[PublicRecordSummary], str], size: int
    ) -> ui.sources.Position | None:
        if self._sort is not RecordListSort.CATALOGUE:
            return None
        offset = await self._client.current_application().public_records.catalogue_offset(
            int(key), filters=self._filters
        )
        return None if offset is None else ui.sources.Position(offset=offset // size * size)

    @override
    async def read(self, offset: int, limit: int) -> ui.sources.Slice[PublicRecordSummary]:
        page = await self._client.current_application().public_records.list_page(
            selector=PageSelector(offset=offset),
            page_size=limit,
            sort=self._sort,
            filters=self._filters,
        )
        return ui.sources.Slice(page.items, page.total)


class RecordSession(widgets.BrowseSession[PublicRecordSummary]):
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
    open_build: BuildOpener,
    *,
    review: HolderReview,
    filters: RecordListFilters,
    sort: RecordListSort = RecordListSort.CATALOGUE,
    key: str = "records",
    empty: Text | None = None,
) -> widgets.Browser[PublicRecordSummary, ComponentsV2Target, AppRequest]:
    """Keep the selected record available while its holder is opened in the catalogue."""

    scope = filters.version or filters.version_scope

    def detail(record: PublicRecordSummary) -> AppNode:
        holders = record.holder_build_ids
        sole_holder = holders[0] if len(holders) == 1 and record.criterion is not RecordCriterion.FRONTIER else None
        changed_at = timestamp_text(record.changed_at, style="R") if record.changed_at is not None else None
        return RecordResults(
            record.catalogue_name.formal,
            record.criterion,
            holders,
            open_build,
            build_kind=record.build_kind,
            release=record.release.name(record.edition) if record.release else None,
            details=(
                bool(record.metrics or record.holders)
                and ui.paragraph(Text.join("\n", record_result_line(record))).truncate(),
                changed_at is not None and ui.note(md_tr(t"record-browse-changed = Changed {changed_at}")),
                record.refresh_pending
                and ui.note(tr(t"record-browse-pending = Newer inputs are waiting to be checked.")),
                ui.actions(
                    history_action(record.record_id, record.release),
                    follow_control(
                        SubscriptionTarget(
                            SubscriptionKind.RECORD,
                            record_id=record.record_id,
                            # Follows name a release by ID, but saved filters by number.
                            record_scope=str(record.release.version_id) if record.release and "." in scope else scope,
                        )
                    ),
                    more=review.actions(sole_holder) if sole_holder is not None else (),
                    overflow="menu",
                ),
            ),
        )

    session = RecordSession(
        RecordSource(client, filters, sort),
        identity=lambda record: str(record.record_id),
        pagination=ui.pages.numbered(size=CATALOGUE_PAGE_SIZE, adjustable=True, maximum=MAX_CATALOGUE_PAGE_SIZE),
    )
    return widgets.Browser(
        session,
        key=key,
        label=session.label,
        summary=lambda record: catalogue_row(session.label(record), *record_result_line(record)),
        detail=detail,
        overflow=widgets.PageOverflow.KEEP,
        title=tr(t"record-browse-title = Records"),
        empty=empty or tr(t"record-browse-empty = No published records are available."),
    )
