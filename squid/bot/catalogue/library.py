"""Private bookmarks and named collections of catalogue builds."""

from functools import partial
from typing import Any, Self, override
from uuid import UUID

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import ensure_account
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.discovery import build_entry
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import CHROME, tr, truncate_display_text
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.collections.models import CollectionVisibility
from squid.core.collections.service import (
    AddEntry,
    CatalogueTarget,
    CollectionCreate,
    CollectionDetail,
    CollectionSummary,
    RemoveEntry,
)
from squid.core.errors import ValidationError
from squid.core.pagination import FIRST_PAGE, Page, PageAnchor, PageSelector, offset_page
from squid.runtime import BotApplication
from squid_i18n import Text

router = AppRoutes()


class LibraryScreen(sd.Screen[None, Any, RedstoneSquid]):
    policy = sd.ResponseSpec(audience="personal", timeout=900)
    searches: tuple[tuple[int, str], ...] = sl.state(())
    bookmarked: bool = sl.state(False)
    collections: bool = sl.state(False)
    detail: CollectionDetail | None = sl.state(None, opaque=True)
    page: Page[CollectionSummary] | Page[PublicBuildSummary] = sl.state(Page((), 0, None, None), opaque=True)

    def __init__(self, account_id: int, site: str | None, build_id: int | None):
        self.account_id = account_id
        self.site = site
        self.target = CatalogueTarget(kind="build", id=build_id) if build_id else None
        self.collections = self.target is not None

    @router.route("/builds/{build_id}/save")
    @classmethod
    async def for_build(cls, request: AppRequest, build_id: int) -> Self:
        return await cls.open(request, build_id=build_id)

    @classmethod
    async def open(cls, request: AppRequest, *, build_id: int | None = None, collection: str | None = None) -> Self:
        await ensure_account(request)
        actor = await request.client.actors.resolve(request, refresh=True)
        app = request.client.application_for(actor)
        screen = cls(actor.require_account_id(), request.client.notification_site_url, build_id)
        if build_id is not None:
            await app.build_queries.require_public(build_id)
            screen.bookmarked = bool(await app.favourites.matching([build_id]))
        if collection:
            try:
                identifier = UUID(collection.strip().rstrip("/").split("/")[-1])
            except ValueError as exc:
                raise ValidationError(tr(t"library-invalid = Enter a collection link or ID.")) from exc
            screen.detail = await app.collections.get(identifier, include_private=True)
            screen.collections = True
        await screen._load(app)
        return screen

    async def _acting(self, event: sd.ActionEvent[RedstoneSquid]) -> BotApplication:
        request = event.context
        actor = await request.client.actors.resolve(request, refresh=True)
        if actor.require_account_id() != self.account_id:
            raise ScreenUnavailable(tr(t"library-changed = Your account changed. Reopen Saved builds."))
        return request.client.application_for(actor)

    async def _load(self, app: BotApplication, selector: PageSelector = FIRST_PAGE) -> None:
        if self.detail:
            entries = tuple(item.card for item in self.detail.entries if isinstance(item.card, PublicBuildSummary))
            self.page = offset_page(entries, offset=selector.offset, page_size=4)
        elif self.collections:
            self.page = await app.collections.list_owned(selector, 5, self.target)
        else:
            self.page = await app.favourites.page(selector, 4)
            self.searches = tuple(
                (row.id, row.search_query) for row in await app.notifications.subscriptions() if row.search_query
            )

    async def _turn(self, anchor: PageAnchor | None, event: sd.PressEvent[RedstoneSquid]) -> None:
        if anchor:
            app = await self._acting(event)
            if self.detail:
                self.detail = await app.collections.get(self.detail.id, include_private=True)
            await self._load(app, anchor.selector())

    async def _switch(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        if self.detail:
            self.detail = None
        else:
            self.collections = not self.collections
        await self._load(await self._acting(event))

    async def _bookmark(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        assert self.target is not None
        service = (await self._acting(event)).favourites
        if self.bookmarked:
            await service.remove(self.target.id)
        else:
            await service.save(self.target.id)
        self.bookmarked = not self.bookmarked

    async def _choose(self, item: CollectionSummary, event: sd.PressEvent[RedstoneSquid]) -> None:
        app = await self._acting(event)
        if self.target:
            change = RemoveEntry(item.entry_id) if item.entry_id else AddEntry(target=self.target)
            await app.collections.edit(item.id, item.revision, change)
        else:
            self.detail = await app.collections.get(item.id, include_private=True)
        await self._load(app)

    async def _create(self, event: sd.SubmitEvent[RedstoneSquid]) -> None:
        app = await self._acting(event)
        settings = CollectionCreate(
            title=str(event.values["title"]),
            visibility=CollectionVisibility.UNLISTED
            if event.values.get("sharing") == "link"
            else CollectionVisibility.PRIVATE,
            first_entry=AddEntry(target=self.target) if self.target else None,
        )
        created = await app.collections.create(settings)
        self.detail = await app.collections.get(created.id, include_private=True)
        await self._load(app)

    @override
    def render(self) -> tuple[sd.ScreenNode[RedstoneSquid], ...]:
        nodes: list[sd.ScreenNode[RedstoneSquid]] = []
        if self.detail:
            collection_id = self.detail.id
            nodes.append(sl.heading(Text(self.detail.title)))
            if self.detail.visibility != CollectionVisibility.PRIVATE:
                if self.site:
                    nodes.append(
                        sl.action_row(
                            sl.link(
                                tr(t"library-share = Share link"),
                                f"{self.site}/collections/{self.detail.id}",
                                key="share",
                            )
                        )
                    )
                else:
                    nodes.append(sl.paragraph(tr(t"library-code = Collection ID · {collection_id!s}")))
        elif self.target:
            build_id = self.target.id
            nodes.append(sl.heading(tr(t"library-save = Save build #{build_id!s}")))
            nodes.append(
                sl.action_row(
                    sl.action(
                        tr(t"library-unsave = Remove bookmark")
                        if self.bookmarked
                        else tr(t"library-bookmark = Bookmark"),
                        self._bookmark,
                        key="bookmark",
                    )
                )
            )
        else:
            nodes.append(
                sl.heading(
                    tr(t"library-collections = Collections") if self.collections else tr(t"library-saved = Bookmarks")
                )
            )
        for item in self.page.items:
            if isinstance(item, PublicBuildSummary):
                nodes.append(build_entry(item))
                continue
            name = truncate_display_text(item.title, 64)
            label = Text(name)
            if self.target:
                label = (
                    tr(t"library-remove = Remove from {name}") if item.entry_id else tr(t"library-add = Add to {name}")
                )
            nodes.append(sl.action_row(sl.action(label, partial(self._choose, item), key=f"collection-{item.id}")))
        if not self.page.items and (self.detail or not self.collections):
            nodes.append(sl.paragraph(tr(t"library-empty = No builds saved here yet.")))
        if self.page.prev or self.page.next:
            nodes.append(
                sl.action_row(
                    sl.action(
                        CHROME.previous,
                        partial(self._turn, self.page.prev),
                        available=bool(self.page.prev),
                        key="previous",
                    ),
                    sl.action(
                        CHROME.next, partial(self._turn, self.page.next), available=bool(self.page.next), key="next"
                    ),
                )
            )
        if self.searches and not self.collections:
            nodes.append(
                sl.paginated(
                    *(
                        sl.action_row(
                            sl.routed_action(
                                truncate_display_text(query, 75),
                                f"ui:/saved-search/{identifier}",
                                key=f"search-{identifier}",
                            )
                        )
                        for identifier, query in self.searches
                    ),
                    title=tr(t"library-searches = Saved searches"),
                    key="searches",
                    page_size=4,
                )
            )
        create = sl.forms.FormSpec[AppRequest](
            tr(t"library-new = New collection"),
            (
                sl.forms.TextField(key="title", label=tr(t"library-title = Name"), maximum=80),
                sl.forms.ChoiceField(
                    key="sharing",
                    label=tr(t"library-sharing = Who can open it?"),
                    required=False,
                    options=(
                        sl.forms.ChoiceOption("private", tr(t"library-private = Only me"), "private"),
                        sl.forms.ChoiceOption("link", tr(t"library-link = Anyone with the link"), "link"),
                    ),
                ),
            ),
        )
        nodes.append(
            sl.action_row(
                self.collections
                and not self.detail
                and sl.form_trigger(create.title, create, key="new", on_submit=self._create),
                (self.detail is not None or not self.target)
                and sl.action(
                    tr(t"library-back = Back")
                    if self.detail
                    else tr(t"library-saved = Bookmarks")
                    if self.collections
                    else tr(t"library-collections = Collections"),
                    self._switch,
                    key="switch",
                ),
            )
        )
        return tuple(nodes)
