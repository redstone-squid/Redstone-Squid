"""Bookmark a build or change which collections hold it."""

from functools import partial
from typing import Any, Self, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import ensure_account
from squid.bot.app import RedstoneSquid
from squid.bot.frame import ScreenFrame
from squid.bot.page_source import PageSource
from squid.bot.routes import AppNode, AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import tr, truncate_display_text
from squid.core.collections.models import CollectionVisibility
from squid.core.collections.service import (
    AddEntry,
    CatalogueTarget,
    CollectionCreate,
    CollectionSummary,
    RemoveEntry,
)
from squid.runtime import BotApplication
from squid_ui.ext.discord import ActionEvent, PressEvent, ResponseSpec, Screen, SubmitEvent

router = AppRoutes()

NEW_COLLECTION = ui.forms.FormSpec[AppRequest](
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
        service = (await acting(event, self.account_id)).favourites
        if self.bookmarked:
            await service.remove(self.target.id)
        else:
            await service.save(self.target.id)
        self.bookmarked = not self.bookmarked

    async def _toggle(self, item: CollectionSummary, event: PressEvent[RedstoneSquid]) -> None:
        app = await acting(event, self.account_id)
        change = RemoveEntry(item.entry_id) if item.entry_id else AddEntry(target=self.target)
        await app.collections.edit(item.id, item.revision, change)
        self.collections.refresh()

    def _row(self, item: CollectionSummary) -> AppNode:
        name = truncate_display_text(item.title, 64)
        label = tr(t"library-remove = Remove from {name}") if item.entry_id else tr(t"library-add = Add to {name}")
        return ui.action_row(ui.action(label, partial(self._toggle, item), key=f"collection-{item.id}"))

    async def _create(self, event: SubmitEvent[RedstoneSquid]) -> None:
        app = await acting(event, self.account_id)
        await app.collections.create(collection_settings(event, self.target))
        self.collections.refresh()

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        controls = self.collections.controls(key="collections")
        collections = controls.loaded.batch.items if controls.loaded is not None else ()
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
                controls.paginated(*map(self._row, collections), key="collection-items"),
                *controls.feedback(),
            ),
            actions=(ui.form_trigger(NEW_COLLECTION.title, NEW_COLLECTION, key="new", on_submit=self._create),),
        )


async def acting(event: ActionEvent[RedstoneSquid], account_id: int) -> BotApplication:
    """The application for the presser, refusing a press after the account changed."""
    request = event.context
    actor = await request.client.actors.resolve(request, refresh=True)
    if actor.require_account_id() != account_id:
        raise ScreenUnavailable(tr(t"library-changed = Your account changed. Reopen Saved builds."))
    return request.client.application_for(actor)


def collection_settings(event: SubmitEvent[RedstoneSquid], target: CatalogueTarget | None) -> CollectionCreate:
    return CollectionCreate(
        title=str(event.values["title"]),
        visibility=CollectionVisibility.UNLISTED
        if event.values.get("sharing") == "link"
        else CollectionVisibility.PRIVATE,
        first_entry=AddEntry(target=target) if target else None,
    )
