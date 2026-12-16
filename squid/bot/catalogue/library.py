"""Private bookmarks and named collections of catalogue builds."""

from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, Self, override
from uuid import UUID

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import ensure_account
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.discovery import build_entry
from squid.bot.frame import ScreenFrame
from squid.bot.page_source import PageSource
from squid.bot.routes import AppNode, AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import tr, truncate_display_text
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
from squid.runtime import BotApplication
from squid_i18n import Text
from squid_ui.ext.discord import ActionEvent, PressEvent, ResponseSpec, Screen, SubmitEvent

router = AppRoutes()

_NEW_COLLECTION = ui.forms.FormSpec[AppRequest](
    tr(t"library-new = New collection"),
    (
        ui.forms.TextField(key="title", label=tr(t"library-title = Name"), maximum=80),
        ui.forms.ChoiceField(
            key="sharing",
            label=tr(t"library-sharing = Who can open it?"),
            required=False,
            options=(
                ui.forms.ChoiceOption("private", tr(t"library-private = Only me"), "private"),
                ui.forms.ChoiceOption("link", tr(t"library-link = Anyone with the link"), "link"),
            ),
        ),
    ),
)


class LibraryScreen(Screen[None, Any, RedstoneSquid]):
    """Bookmarks and collections in tabs. An opened collection is one Back step above them."""

    policy = ResponseSpec(audience="personal", timeout=900)
    opened: _CollectionView | None = ui.state(None, opaque=True)

    def __init__(
        self, app: BotApplication, account_id: int, site: str | None, searches: tuple[tuple[int, str], ...]
    ) -> None:
        self.account_id = account_id
        self.site = site
        self.searches = searches
        self.navigation = widgets.Navigation()
        self.bookmarks = widgets.BrowseSession[PublicBuildSummary](
            PageSource(app.favourites.page), identity=lambda build: str(build.id), pagination=ui.pages.auto(size=4)
        )
        self.collections = widgets.Browser[CollectionSummary, Any, AppRequest](
            PageSource(lambda selector, size: app.collections.list_owned(selector, size, None)),
            key="collections",
            identity=lambda item: str(item.id),
            label=lambda item: truncate_display_text(item.title, 64),
            detail=lambda item: _CollectionView(site, partial(app.collections.get, item.id, include_private=True)),
            pagination=ui.pages.auto(size=5),
            empty=ui.paragraph(tr(t"library-no-collections = You have no collections yet.")),
        )
        self.tabs = widgets.Tabs[Any, AppRequest](
            (
                widgets.Tab("bookmarks", tr(t"library-saved = Bookmarks"), self._bookmarks),
                widgets.Tab(
                    "collections",
                    tr(t"library-collections = Collections"),
                    (
                        self.collections,
                        ui.action_row(
                            ui.form_trigger(_NEW_COLLECTION.title, _NEW_COLLECTION, key="new", on_submit=self._create)
                        ),
                    ),
                ),
            ),
            key="library-tabs",
        )

    @classmethod
    async def open(cls, request: AppRequest, *, collection: str | None = None) -> Self:
        """Open the library, or the collection named by a link or ID above it."""
        await ensure_account(request)
        actor = await request.client.actors.resolve(request, refresh=True)
        app = request.client.application_for(actor)
        searches = tuple(
            (row.id, row.search_query) for row in await app.notifications.subscriptions() if row.search_query
        )
        site = request.client.notification_site_url
        screen = cls(app, actor.require_account_id(), site, searches)
        if collection:
            try:
                identifier = UUID(collection.strip().rstrip("/").split("/")[-1])
            except ValueError as exc:
                raise ValidationError(tr(t"library-invalid = Enter a collection link or ID.")) from exc
            detail = await app.collections.get(identifier, include_private=True)
            screen._open(_CollectionView(site, partial(app.collections.get, identifier, include_private=True), detail))
        return screen

    def _open(self, view: _CollectionView) -> None:
        self.opened = view
        self.navigation.enter(self, scope=(), is_open=lambda: self.opened is not None, close=self._close)

    def _close(self) -> None:
        self.opened = None

    def _bookmarks(self) -> tuple[AppNode, ...]:
        controls = self.bookmarks.controls(key="bookmarks")
        loaded = controls.loaded
        builds = loaded.batch.items if loaded is not None else ()
        steps = controls.page_steps()
        return (
            *(build_entry(build) for build in builds),
            *(
                (ui.paragraph(tr(t"library-empty = No builds saved here yet.")),)
                if loaded is not None and not builds
                else ()
            ),
            *((ui.action_row(*steps, key="bookmark-pages"),) if steps else ()),
            *controls.feedback(),
            *(
                (
                    ui.paginated(
                        *(
                            ui.action_row(
                                ui.routed_action(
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
                    ),
                )
                if self.searches
                else ()
            ),
        )

    async def _create(self, event: SubmitEvent[RedstoneSquid]) -> None:
        app = await _acting(event, self.account_id)
        created = await app.collections.create(_collection_settings(event, None))
        self.collections.session.refresh()
        self._open(
            _CollectionView(
                self.site,
                partial(app.collections.get, created.id, include_private=True),
                await app.collections.get(created.id, include_private=True),
            )
        )

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        ui.provide(widgets.navigation.current, self.navigation)
        return ScreenFrame(body=self.opened if self.opened is not None else self.tabs)


class SaveBuildScreen(Screen[None, Any, RedstoneSquid]):
    """Bookmark one build and add it to or remove it from the viewer's collections."""

    policy = ResponseSpec(audience="personal", timeout=900)
    bookmarked: bool = ui.state(False)

    def __init__(self, app: BotApplication, account_id: int, build_id: int, *, bookmarked: bool) -> None:
        self.account_id = account_id
        self.target = CatalogueTarget(kind="build", id=build_id)
        self.bookmarked = bookmarked
        self.collections = widgets.BrowseSession[CollectionSummary](
            PageSource(lambda selector, size: app.collections.list_owned(selector, size, self.target)),
            identity=lambda item: str(item.id),
            pagination=ui.pages.auto(size=5),
        )

    @router.route("/builds/{build_id}/save")
    @classmethod
    async def open(cls, request: AppRequest, build_id: int) -> Self:
        await ensure_account(request)
        actor = await request.client.actors.resolve(request, refresh=True)
        app = request.client.application_for(actor)
        await app.build_queries.require_public(build_id)
        bookmarked = bool(await app.favourites.matching([build_id]))
        return cls(app, actor.require_account_id(), build_id, bookmarked=bookmarked)

    async def _bookmark(self, event: PressEvent[RedstoneSquid]) -> None:
        service = (await _acting(event, self.account_id)).favourites
        if self.bookmarked:
            await service.remove(self.target.id)
        else:
            await service.save(self.target.id)
        self.bookmarked = not self.bookmarked

    async def _toggle(self, item: CollectionSummary, event: PressEvent[RedstoneSquid]) -> None:
        app = await _acting(event, self.account_id)
        change = RemoveEntry(item.entry_id) if item.entry_id else AddEntry(target=self.target)
        await app.collections.edit(item.id, item.revision, change)
        self.collections.refresh()

    async def _create(self, event: SubmitEvent[RedstoneSquid]) -> None:
        app = await _acting(event, self.account_id)
        await app.collections.create(_collection_settings(event, self.target))
        self.collections.refresh()

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        controls = self.collections.controls(key="collections")
        loaded = controls.loaded
        rows: list[AppNode] = []
        for item in loaded.batch.items if loaded is not None else ():
            name = truncate_display_text(item.title, 64)
            label = tr(t"library-remove = Remove from {name}") if item.entry_id else tr(t"library-add = Add to {name}")
            rows.append(ui.action_row(ui.action(label, partial(self._toggle, item), key=f"collection-{item.id}")))
        steps = controls.page_steps()
        build_id = self.target.id
        return ScreenFrame(
            title=tr(t"library-save = Save build #{build_id!s}"),
            body=(
                ui.action_row(
                    ui.action(
                        tr(t"library-unsave = Remove bookmark")
                        if self.bookmarked
                        else tr(t"library-bookmark = Bookmark"),
                        self._bookmark,
                        key="bookmark",
                    )
                ),
                *rows,
                *((ui.action_row(*steps, key="collection-pages"),) if steps else ()),
                *controls.feedback(),
            ),
            actions=(ui.form_trigger(_NEW_COLLECTION.title, _NEW_COLLECTION, key="new", on_submit=self._create),),
        )


class _CollectionView(ui.Component[Any, AppRequest]):
    """One collection's sharing and builds, loaded when first shown unless supplied."""

    detail: CollectionDetail | None = ui.state(None, opaque=True)

    def __init__(
        self,
        site: str | None,
        load: Callable[[], Awaitable[CollectionDetail]],
        detail: CollectionDetail | None = None,
    ) -> None:
        self.site = site
        self.load = load
        self.detail = detail

    @override
    async def on_load(self) -> None:
        if self.detail is None:
            self.detail = await self.load()

    @override
    def render(self) -> tuple[AppNode, ...]:
        detail = self.detail
        if detail is None:
            return (ui.status(tr(t"library-loading = Loading collection…")),)
        collection_id = detail.id
        sharing: AppNode | None = None
        if detail.visibility != CollectionVisibility.PRIVATE:
            sharing = (
                ui.action_row(
                    ui.link(tr(t"library-share = Share link"), f"{self.site}/collections/{detail.id}", key="share")
                )
                if self.site
                else ui.paragraph(tr(t"library-code = Collection ID · {collection_id!s}"))
            )
        builds = tuple(item.card for item in detail.entries if isinstance(item.card, PublicBuildSummary))
        return (
            ui.heading(Text(detail.title)),
            *((sharing,) if sharing is not None else ()),
            ui.paginated(*(build_entry(build) for build in builds), key=f"collection-{detail.id}", page_size=4)
            if builds
            else ui.paragraph(tr(t"library-empty = No builds saved here yet.")),
        )


async def _acting(event: ActionEvent[RedstoneSquid], account_id: int) -> BotApplication:
    """The application for the presser, refusing a press after the account changed."""
    request = event.context
    actor = await request.client.actors.resolve(request, refresh=True)
    if actor.require_account_id() != account_id:
        raise ScreenUnavailable(tr(t"library-changed = Your account changed. Reopen Saved builds."))
    return request.client.application_for(actor)


def _collection_settings(event: SubmitEvent[RedstoneSquid], target: CatalogueTarget | None) -> CollectionCreate:
    return CollectionCreate(
        title=str(event.values["title"]),
        visibility=CollectionVisibility.UNLISTED
        if event.values.get("sharing") == "link"
        else CollectionVisibility.PRIVATE,
        first_entry=AddEntry(target=target) if target else None,
    )
