"""Private drill-downs from shared creator and credit cards."""

from functools import partial
from itertools import batched
from typing import Any, Self, override
from uuid import UUID

import squid_ui as ui
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.build_label import build_count
from squid.bot.catalogue.build_records import HistoryScreen
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import tr, truncate_display_text
from squid.core.builds.application.queries import Specialist
from squid.core.builds.domain import BuildCategory, BuildListFilters
from squid.core.catalogue.application.portfolio import Portfolio
from squid.core.records.application.metrics import MetricUnit, RecordMetric
from squid.core.records.domain import BuildKind, RecordFact
from squid.core.search.application.completion import render_value
from squid.core.vocabulary import BUILD_KINDS, DOOR_ORIENTATIONS, RECORD_FACTS
from squid_ui.ext.discord import ChoiceEvent, PressEvent, ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()
type Node = ui.LayoutNode[ComponentsV2Target, AppRequest]

SPECIALTIES = {
    **{key: (name, BuildListFilters(door_orientations=(key,))) for key, name in DOOR_ORIENTATIONS.items()},
    **{
        kind.value: (BUILD_KINDS[kind], BuildListFilters(categories=(BuildCategory(kind.value.title()),)))
        for kind in (BuildKind.EXTENDER, BuildKind.ENTRANCE, BuildKind.UTILITY)
    },
}


class Specialists(Screen[None, Any, RedstoneSquid]):
    policy = ResponseSpec(audience="personal", timeout=300)
    category: str = ui.state("Door")
    people: tuple[Specialist, ...] = ui.state(())

    @router.route("/specialists")
    @classmethod
    async def open(cls, request: AppRequest) -> Self:
        screen = cls()
        screen.people = await request.client.current_application().catalogue_stats.specialists(
            SPECIALTIES[screen.category][1]
        )
        return screen

    async def _change(self, event: ChoiceEvent[RedstoneSquid]) -> None:
        self.category = event.selected[0]
        self.people = await event.context.client.current_application().catalogue_stats.specialists(
            SPECIALTIES[self.category][1]
        )

    async def _open(self, event: ChoiceEvent[RedstoneSquid]) -> None:
        person = self.people[int(event.selected[0])]
        address = f"/creators/{person.account_id}" if person.account_id else f"/credits/{person.alias_id}"
        await event.context.client.ui_router.dispatch(event.context, address)

    @override
    def render(self) -> tuple[Node, ...]:
        category = SPECIALTIES[self.category][0]
        heading = ui.heading(tr(t"specialists-heading = {category} creators and designers"))
        choose = ui.choices(
            *(ui.choice(label, key=key) for key, (label, _) in SPECIALTIES.items()),
            selection=(self.category,),
            key="specialty",
            on_change=self._change,
        )
        if not self.people:
            return heading, choose, ui.note(tr(t"specialists-empty = No creators credited yet."))
        pages: list[Node] = []
        for n, batch in enumerate(batched(enumerate(self.people), 5, strict=False)):
            pages.append(
                ui.stack(
                    ui.paragraph(
                        "\n".join(
                            f"{truncate_display_text(p.name, 80)} · {build_count(p.build_count).resolve()}"
                            for _, p in batch
                        )
                    ),
                    ui.choices(
                        *(
                            ui.choice(
                                truncate_display_text(p.name, 90), key=str(i), description=build_count(p.build_count)
                            )
                            for i, p in batch
                        ),
                        key=f"specialists-{n}",
                        placeholder=tr(t"specialists-open = Open a creator or credited name"),
                        on_change=self._open,
                    ),
                ).unbreakable()
            )
        return (
            heading,
            choose,
            pages[0] if len(pages) == 1 else ui.paginated(*pages, key=f"people-{self.category}", title="", page_size=1),
        )


class PortfolioScreen(Screen[None, Any, RedstoneSquid]):
    policy = ResponseSpec(audience="personal", timeout=600)
    tab: str = ui.state("")

    def __init__(self, name: str, portfolio: Portfolio, query: str, *, credited_name: bool = False) -> None:
        self.name = name
        self.portfolio = portfolio
        self.query = query
        self.credited_name = credited_name

    @router.route("/creators/{public_id}/portfolio")
    @classmethod
    async def open(cls, request: AppRequest, public_id: UUID) -> Self:
        app = request.client.current_application()
        profile = await app.accounts.get_public_profile(public_id)
        if profile is None or profile.hidden:
            raise ScreenUnavailable(
                tr(t"bot-verify-that-creator-page-could-not-be-found = That creator page could not be found.")
            )
        public_id = profile.canonical_public_id or profile.public_id
        name = profile.display_name or (
            profile.aliases[0].name if profile.aliases else tr(t"creator-page-fallback-name = Creator").resolve()
        )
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

    async def _show(self, tab: str, _event: ui.PressEvent[AppRequest]) -> None:
        self.tab = tab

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
            elif alias := await request.client.current_application().accounts.get_creator_alias(person.name):
                await PortfolioScreen.credited(request, alias_id=alias.id)
            else:
                query = f"creator:{render_value(person.name, quoted=True)}"
                await request.respond(await BuildBrowseScreen.create_search(request, query=query, typed=False))
        else:
            title = (self.portfolio.current if tab == "current" else self.portfolio.former)[index]
            await HistoryScreen.open(
                request, record_id=title.record_id, release_id=title.release.version_id if title.release else None
            )

    @override
    def render(self) -> tuple[Node, ...]:
        portfolio = self.portfolio
        years = portfolio.builds.builds_by_year
        nodes: list[Node] = [ui.heading(self.name), ui.note(build_count(len(portfolio.builds.build_ids)))]
        if years:
            nodes.append(ui.paragraph(" · ".join(f"{year.year} ({year.count})" for year in years[-8:])))
        tabs = {
            key: label
            for key, label, items in (
                (
                    "best",
                    tr(t"portfolio-credit-bests = Best under this name")
                    if self.credited_name
                    else tr(t"portfolio-best = Personal bests"),
                    portfolio.bests,
                ),
                ("current", tr(t"portfolio-current = Current records"), portfolio.current),
                ("former", tr(t"portfolio-former = Former records"), portfolio.former),
                ("people", tr(t"portfolio-people = Collaborators"), portfolio.builds.collaborators),
            )
            if items
        }
        active = self.tab or next(iter(tabs), "")
        if active:
            nodes.append(ui.heading(tabs[active]))
            nodes.append(self._entries(active))
        if portfolio.builds.build_ids:
            nodes.append(
                ui.action_row(
                    *(
                        ui.action(
                            label,
                            partial(self._show, key),
                            key=key,
                            emphasis=ui.semantic.Emphasis.STRONG if key == active else ui.semantic.Emphasis.NORMAL,
                        )
                        for key, label in tabs.items()
                        if len(tabs) > 1
                    ),
                    ui.action(tr(t"creator-page-builds = Builds"), self._builds, key="builds"),
                )
            )
        return tuple(nodes)

    def _entries(self, tab: str) -> Node:
        rows: list[tuple[str, str]] = []
        if tab == "best":
            prompt = tr(t"portfolio-build = Open a build")
            for best in self.portfolio.bests:
                unit = MetricUnit.BLOCKS if best.measurement == RecordFact.FIXED_VOLUME else MetricUnit.GAME_TICKS
                points = []
                for point in best.improvements[-3:]:
                    metric = RecordMetric.render(point.value, unit).display
                    points.append(f"{point.submitted.year} · {metric}" if point.submitted else metric)
                title = f"{best.category} · {best.edition}" if best.edition else best.category
                rows.append((title, f"{RECORD_FACTS[best.measurement].resolve()}   {' → '.join(points)}"))
        elif tab == "people":
            prompt = tr(t"portfolio-collaborator = Open a collaborator")
            rows.extend((p.name, build_count(p.shared_builds).resolve()) for p in self.portfolio.builds.collaborators)
        else:
            prompt = tr(t"portfolio-history = Open record history")
            for title_record in self.portfolio.current if tab == "current" else self.portfolio.former:
                scope = (
                    title_record.release.name(title_record.edition) if title_record.release else title_record.edition
                )
                if title_record.until:
                    end = str(title_record.until.date())
                    scope += " · " + tr(t"portfolio-until = Until {end}").resolve()
                elif title_record.since:
                    start = str(title_record.since.date())
                    scope += " · " + tr(t"record-history-since = Since {start}").resolve()
                rows.append((title_record.catalogue_name.inline, scope))
        pages: list[Node] = []
        for n, batch in enumerate(batched(enumerate(rows), 5, strict=False)):
            pages.append(
                ui.stack(
                    *(
                        ui.stack(ui.paragraph(truncate_display_text(label, 240)), ui.note(detail))
                        for _, (label, detail) in batch
                    ),
                    ui.choices(
                        *(
                            ui.choice(
                                truncate_display_text(label, 95),
                                key=str(index),
                                description=truncate_display_text(detail, 95),
                            )
                            for index, (label, detail) in batch
                        ),
                        key=f"open-{tab}-{n}",
                        placeholder=prompt,
                        on_change=partial(self._open, tab),
                    ),
                ).unbreakable()
            )
        return pages[0] if len(pages) == 1 else ui.paginated(*pages, key=tab + "-pages", title="", page_size=1)
