"""Private drill-downs from shared creator and credit cards."""

from functools import partial
from typing import Any, Self, override
from uuid import UUID

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.build_label import build_count
from squid.bot.catalogue.build_records import HistoryScreen
from squid.bot.frame import ScreenFrame
from squid.bot.routes import AppContent, AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import tr, truncate_display_text
from squid.core.builds.domain import BuildListFilters
from squid.core.catalogue.application.portfolio import Portfolio
from squid.core.records.application.metrics import MetricUnit, RecordMetric
from squid.core.records.domain import RecordFact
from squid.core.search.application.completion import render_value
from squid.core.vocabulary import RECORD_FACTS
from squid_ui.ext.discord import ChoiceEvent, PressEvent, ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()
_PAGE_SIZE = 5
type Node = ui.LayoutNode[ComponentsV2Target, AppRequest]


class PortfolioScreen(Screen[None, Any, RedstoneSquid]):
    policy = ResponseSpec(audience="personal", timeout=600)

    def __init__(self, name: str, portfolio: Portfolio, query: str, *, credited_name: bool = False) -> None:
        self.name = name
        self.portfolio = portfolio
        self.query = query
        tabs: list[widgets.Tab[ComponentsV2Target, AppRequest]] = []
        # Each tab pages over entry indices, so only the shown page's rows are drawn and planned.
        self.sessions: dict[str, widgets.BrowseSession[int]] = {}
        for key, label, count in (
            (
                "best",
                tr(t"portfolio-credit-bests = Best under this name")
                if credited_name
                else tr(t"portfolio-best = Personal bests"),
                len(portfolio.bests),
            ),
            ("current", tr(t"portfolio-current = Current records"), len(portfolio.current)),
            ("former", tr(t"portfolio-former = Former records"), len(portfolio.former)),
            ("people", tr(t"portfolio-people = Collaborators"), len(portfolio.builds.collaborators)),
        ):
            if not count:
                continue
            source = ui.sources.ListSource(range(count), fixed_groups=True)
            self.sessions[key] = widgets.BrowseSession(
                source,
                identity=str,
                pagination=ui.pages.auto(size=_PAGE_SIZE),
                initial=source.window(ui.sources.ORIGIN, _PAGE_SIZE),
            )
            tabs.append(widgets.Tab(key, label, partial(self._entries, key)))
        self.tabs = widgets.Tabs(tabs, key="portfolio-tabs") if tabs else None

    @router.route("/creators/{public_id}/portfolio")
    @classmethod
    async def open(cls, request: AppRequest, public_id: UUID) -> Self:
        """Open a creator's portfolio. A hidden one opens only for its owner."""
        app = request.client.current_application()
        profile = await app.accounts.get_public_profile(public_id)
        if profile is not None:
            public_id = profile.canonical_public_id or profile.public_id
        if profile is None or (profile.hidden and not await _is_own(request, public_id)):
            raise ScreenUnavailable(
                tr(t"bot-verify-that-creator-page-could-not-be-found = That creator page could not be found.")
            )
        if profile.hidden:
            name = tr(t"portfolio-own = Your portfolio").resolve()
        else:
            name = profile.name or tr(t"creator-page-fallback-name = Creator").resolve()
        return cls(
            name,
            await app.catalogue_stats.portfolio(BuildListFilters(public_account_ids=(public_id,))),
            f"creator:{public_id}",
        )

    @router.route("/credits/{alias_id}")
    @classmethod
    async def credited(cls, request: AppRequest, alias_id: int) -> Self:
        app = request.client.current_application()
        alias = await app.accounts.get_creator_alias(alias_id)
        if alias is None:
            raise ScreenUnavailable(
                tr(t"bot-verify-that-creator-page-could-not-be-found = That creator page could not be found.")
            )
        portfolio = await app.catalogue_stats.portfolio(BuildListFilters(creator_name_ids=(alias.id,)))
        credit = alias.name
        name = tr(t"portfolio-credit-title = Credited as {credit}").resolve()
        return cls(name, portfolio, f"creator:{render_value(alias.name, quoted=True)}", credited_name=True)

    @classmethod
    async def open_name(cls, request: AppRequest, name: str) -> None:
        """Open a credited name's portfolio, or search the catalogue when no stored credit has that name."""
        if alias := await request.client.current_application().accounts.get_creator_alias(name):
            await cls.credited(request, alias_id=alias.id)
            return
        query = f"creator:{render_value(name, quoted=True)}"
        await request.respond(await BuildBrowseScreen.create_search(request, query=query, typed=False))

    async def _builds(self, event: PressEvent[RedstoneSquid]) -> None:
        await event.context.respond(await BuildBrowseScreen.create_search(event.context, query=self.query, typed=False))

    async def _open(self, tab: str, event: ChoiceEvent[RedstoneSquid]) -> None:
        index = int(event.selected[0])
        request = event.context
        if tab == "best":
            best = self.portfolio.bests[index]
            await BuildBrowseScreen.open_detail(request, build_id=best.improvements[-1].build_id)
        elif tab == "people":
            person = self.portfolio.builds.collaborators[index]
            if person.account_id:
                await request.client.ui_router.dispatch(request, f"/creators/{person.account_id}")
            else:
                await self.open_name(request, person.name)
        else:
            title = (self.portfolio.current if tab == "current" else self.portfolio.former)[index]
            await HistoryScreen.open(
                request, record_id=title.record_id, release_id=title.release.version_id if title.release else None
            )

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        portfolio = self.portfolio
        years = portfolio.builds.builds_by_year
        return ScreenFrame(
            title=self.name,
            intro=build_count(len(portfolio.builds.build_ids)),
            body=(
                bool(years) and ui.paragraph(" · ".join(f"{year.year} ({year.count})" for year in years[-8:])),
                self.tabs,
            ),
            actions=(
                bool(portfolio.builds.build_ids)
                and ui.action(tr(t"creator-page-builds = Builds"), self._builds, key="builds"),
            ),
        )

    def _entries(self, tab: str) -> AppContent:
        controls = self.sessions[tab].controls(key=f"{tab}-pages")
        loaded = controls.loaded
        rows = [(index, *self._row(tab, index)) for index in (loaded.batch.items if loaded is not None else ())]
        prompts = {
            "best": tr(t"portfolio-build = Open a build"),
            "people": tr(t"portfolio-collaborator = Open a collaborator"),
        }
        return (
            controls.paginated(
                # One row, so the menu stays with the entries it opens.
                loaded is not None
                and bool(rows)
                and ui.stack(
                    *(
                        ui.stack(ui.paragraph(truncate_display_text(label, 240)), ui.note(detail))
                        for _, label, detail in rows
                    ),
                    ui.choices(
                        *(
                            ui.choice(
                                truncate_display_text(label, 95),
                                key=str(index),
                                description=truncate_display_text(detail, 95),
                            )
                            for index, label, detail in rows
                        ),
                        # A fresh key per page, so a page never shows another page's pick.
                        key=f"open-{tab}-{loaded.position.offset}",
                        placeholder=prompts.get(tab, tr(t"portfolio-history = Open record history")),
                        on_change=ui.command(partial(self._open, tab), mode=ui.NAVIGATION_MODE),
                    ),
                ),
                key=f"{tab}-items",
            ),
            *controls.feedback(),
        )

    def _row(self, tab: str, index: int) -> tuple[str, str]:
        """One entry's label and detail line."""
        if tab == "best":
            best = self.portfolio.bests[index]
            unit = MetricUnit.BLOCKS if best.measurement == RecordFact.FIXED_VOLUME else MetricUnit.GAME_TICKS
            points = []
            for point in best.improvements[-3:]:
                metric = RecordMetric.render(point.value, unit).display
                points.append(f"{point.submitted.year} · {metric}" if point.submitted else metric)
            title = f"{best.category} · {best.edition}" if best.edition else best.category
            return title, f"{RECORD_FACTS[best.measurement].resolve()}   {' → '.join(points)}"
        if tab == "people":
            person = self.portfolio.builds.collaborators[index]
            return person.name, build_count(person.shared_builds).resolve()
        title_record = (self.portfolio.current if tab == "current" else self.portfolio.former)[index]
        scope = title_record.release.name(title_record.edition) if title_record.release else title_record.edition
        if title_record.until:
            end = str(title_record.until.date())
            scope += " · " + tr(t"portfolio-until = Until {end}").resolve()
        elif title_record.since:
            start = str(title_record.since.date())
            scope += " · " + tr(t"record-history-since = Since {start}").resolve()
        return title_record.catalogue_name.inline, scope


async def _is_own(request: AppRequest, public_id: UUID) -> bool:
    actor = await request.client.actors.resolve(request)
    if actor.linked_account_id is None:
        return False
    return (await request.client.application_for(actor).viewer_queries.creator(public_id)).is_self
