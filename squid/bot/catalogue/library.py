"""Private bookmarks and named collections of catalogue builds."""

from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, Self, override
from uuid import UUID

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.creator_page import CreatorPage
from squid.bot.accounts.identity import ensure_account
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.build_records import HOLDER_LIMIT, history_action
from squid.bot.catalogue.discovery import build_entry, open_build
from squid.bot.catalogue.save_build import NEW_COLLECTION, acting, collection_settings
from squid.bot.frame import ScreenFrame
from squid.bot.page_source import PageSource
from squid.bot.routes import AppContent, AppNode, AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import tr, truncate_display_text
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.collections.models import CollectionVisibility
from squid.core.collections.service import (
    CatalogueTarget,
    CollectionDetail,
    CollectionItem,
    CollectionPerson,
    CollectionRecord,
    CollectionSummary,
    CollectionTag,
)
from squid.core.errors import ValidationError
from squid.runtime import BotApplication
from squid_i18n import Text
from squid_ui.ext.discord import ResponseSpec, Screen, SubmitEvent

router = AppRoutes()

# Longer notes may continue on the next page; a message holds 4,000 characters in all.
_WHOLE_NOTE_LIMIT = 1000


@router.route("/saved-search/{identifier}")
async def open_saved_search(request: AppRequest, identifier: int) -> BuildBrowseScreen:
    actor = await request.client.actors.resolve(request, refresh=True)
    follows = await request.client.application_for(actor).notifications.subscriptions()
    for follow in follows:
        if follow.id == identifier and follow.search_query:
            return await BuildBrowseScreen.create_search(request, query=follow.search_query)
    search = request.mention("search")
    raise ScreenUnavailable(tr(t"library-query-gone = That search is no longer saved. Run it again with {search}."))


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
                            ui.form_trigger(NEW_COLLECTION.title, NEW_COLLECTION, key="new", on_submit=self._create)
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
        else:
            screen.opened_from = LibraryScreen.open_index.bind()
        return screen

    @router.route("/library")
    @classmethod
    async def open_index(cls, request: AppRequest) -> Self:
        return await cls.open(request)

    def _open(self, view: _CollectionView) -> None:
        self.opened = view
        self.navigation.enter(self, scope=(), is_open=lambda: self.opened is not None, close=self._close)

    def _close(self) -> None:
        self.opened = None

    def _bookmarks(self) -> AppContent:
        controls = self.bookmarks.controls(key="bookmarks")
        return (
            controls.paginated(
                *map(build_entry, controls.items),
                key="bookmark-items",
                empty=tr(t"library-empty = No builds saved here yet."),
            ),
            *controls.feedback(),
            bool(self.searches)
            and ui.paginated(
                *(
                    ui.action_row(
                        ui.action(
                            truncate_display_text(query, 75),
                            open_saved_search.bind(identifier=identifier),
                            key=f"search-{identifier}",
                        )
                    )
                    for identifier, query in self.searches
                ),
                title=tr(t"library-searches = Saved searches"),
                key="searches",
            ),
        )

    async def _create(self, event: SubmitEvent[RedstoneSquid]) -> None:
        app = await acting(event, self.account_id)
        created = await app.collections.create(collection_settings(event, None))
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


class _CollectionView(ui.Component[Any, AppRequest]):
    """One collection's sharing and entries, loaded when first shown unless supplied."""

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
    def render(self) -> AppContent:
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
        return (
            ui.heading(Text(detail.title)),
            bool(detail.description) and ui.paragraph(Text(detail.description or "")),
            sharing,
            ui.paginated(*map(_entry, detail.entries), key=f"collection-{detail.id}", page_size=4)
            if detail.entries
            else ui.paragraph(tr(t"library-collection-empty = Nothing saved here yet.")),
        )


def _entry(item: CollectionItem) -> AppNode:
    """An entry and the owner's note. Builds are the common case, so only other kinds are named."""
    match item.target, item.card:
        case _, PublicBuildSummary() as build:
            entry = build_entry(build)
        case CatalogueTarget(id=record_id), CollectionRecord() as record:
            entry = _record_entry(record_id, record)
        case CatalogueTarget(id=tag_id), CollectionTag() as tag:
            entry = _tag_entry(tag_id, tag)
        case _, CollectionPerson() as person:
            entry = _creator_entry(person)
        case _:
            entry = ui.note(tr(t"library-entry-unavailable = No longer available"))
    if not item.note:
        return entry
    note = ui.paragraph(Text(item.note))
    if len(item.note) <= _WHOLE_NOTE_LIMIT:
        return ui.cluster(entry, note).unbreakable()
    return ui.cluster(ui.cluster(entry).keep_with_next(), note)


def _record_entry(record_id: int, record: CollectionRecord) -> AppNode:
    holders = record.holders
    shown = holders[:HOLDER_LIMIT]
    lines = [Text(truncate_display_text(record.catalogue_name.inline, 180))]
    if record.deciding_value is not None:
        lines.append(Text(record.deciding_value.display))
    for holder in shown:
        name = f"#{holder.build_id} {holder.given_name or holder.catalogue_name.reference}"
        creators = ", ".join(creator.name for creator in holder.creators)
        lines.append(Text(truncate_display_text(" · ".join(filter(None, (name, creators))), 180)))
    if (remaining := len(holders) - HOLDER_LIMIT) > 0:
        lines.append(tr(t"record-more-holders = {remaining} more holders"))
    if not holders:
        lines.append(tr(t"record-browse-no-holders = No build holds this record yet."))
    return ui.cluster(
        ui.note(tr(t"library-kind-record = Record")),
        ui.paragraph(Text.join("\n", lines)),
        ui.actions(
            *(
                ui.action(
                    tr(t"record-browse-open-holder = Open build #{build_id!s}"),
                    partial(open_build, build_id),
                    key=f"record-{record_id}-build-{build_id}",
                )
                for build_id in (holder.build_id for holder in shown)
            ),
            history_action(record_id, None),
            key=f"record-{record_id}",
            overflow="menu",
        ),
    ).unbreakable()


def _tag_entry(tag_id: int, tag: CollectionTag) -> AppNode:
    lines = [tag.name]
    if tag.definition:
        lines.append(truncate_display_text(tag.definition.split("\n")[0], 180))
    return ui.cluster(
        ui.note(tr(t"library-kind-tag = Tag")),
        ui.paragraph(Text("\n".join(lines))),
        ui.action_row(
            ui.action(
                tr(t"library-tag-builds = Browse builds"),
                BuildBrowseScreen.open_tag_builds.bind(tag_id=tag_id),
                key=f"tag-{tag_id}",
            )
        ),
    ).unbreakable()


def _creator_entry(person: CollectionPerson) -> AppNode:
    return ui.cluster(
        ui.note(tr(t"library-kind-creator = Creator")),
        ui.paragraph(Text(person.name) if person.name else tr(t"creator-page-fallback-name = Creator")),
        ui.action_row(
            ui.action(
                tr(t"library-open-creator = Creator page"),
                CreatorPage.open.bind(public_id=person.id),
                key=f"creator-{person.id}",
            )
        ),
    ).unbreakable()
