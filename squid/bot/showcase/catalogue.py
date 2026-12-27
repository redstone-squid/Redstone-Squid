"""Review catalogue components in Discord with disposable sample data."""

from typing import Any, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.record_display import RecordResults
from squid.bot.routes import AppNode, AppRequest
from squid.bot.submission.build_card import build_card
from squid.bot.ui import tr
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.builds.models import Door
from squid.core.catalogue.domain import FormalHeading
from squid.core.records.domain.models import BuildKind, RecordCriterion
from squid_ui.ext.discord import ResponseSpec, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target


class CataloguePreview(Screen[None, Any, RedstoneSquid]):
    policy = ResponseSpec(audience="personal", session=SessionSpec("layout-catalogue"))

    def __init__(self) -> None:
        heading = FormalHeading("Smallest 2x2 Seamless Door", "Observerless")
        holders = tuple(range(42, 72))
        published = RecordResults(
            heading,
            RecordCriterion.SMALLEST,
            holders,
            self._open_holder,
            build_kind=BuildKind.DOOR,
        )
        search = RecordResults(
            heading,
            RecordCriterion.SMALLEST,
            holders,
            self._open_holder,
            render_line=lambda line: (
                ui.md(t"Smallest **2x2** Seamless Door") if line == heading.first_line else ui.plain(line)
            ),
            current_holder=holders[0],
        )
        build = Door(
            id=holders[0],
            submission_status=BuildStatus.APPROVED,
            width=3,
            height=4,
            depth=2,
            door_width=2,
            door_height=2,
            door_depth=1,
            normal_opening_time=8,
            component_restrictions=["Observerless"],
            release_declaration=BuildCompatibility(
                (EditionClaims("Java", (ReleaseClaim("from", "1.20.0"),)),)
            ).to_json(),
        )
        self.tabs = widgets.Tabs[ComponentsV2Target, AppRequest](
            (
                widgets.Tab("published", tr(t"layout-catalogue-published = Published record"), published),
                widgets.Tab("search", tr(t"layout-catalogue-search = Search result"), search),
                widgets.Tab[ComponentsV2Target, AppRequest](
                    "build", tr(t"layout-catalogue-build = Build card"), build_card(build)
                ),
            ),
            key="catalogue-preview",
        )

    @override
    def render(self) -> tuple[AppNode, ...]:
        return (self.tabs,)

    async def _open_holder(self, build_id: int, event: ui.PressEvent[AppRequest]) -> None:
        await event.notice(tr(t"layout-catalogue-sample-holder = Sample holder #{build_id!s}"))
