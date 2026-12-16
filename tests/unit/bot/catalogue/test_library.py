"""Personal collection and discovery surfaces."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest

from squid.bot.catalogue import library
from squid.bot.catalogue.discovery import SimilarScreen
from squid.bot.catalogue.library import LibraryScreen, SaveBuildScreen
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Door
from squid.core.collections.favourites import FavouriteService
from squid.core.collections.models import CollectionVisibility
from squid.core.collections.service import CollectionDetail, CollectionItem, CollectionService, CollectionSummary
from squid.core.pagination import Page
from squid_ui.ext.discord.testing import stage
from tests.support.services import bot_application

pytestmark = pytest.mark.usefixtures("discord_screen_context")

EMPTY = Page((), 0, None, None)


async def test_bookmark_can_be_undone_in_place() -> None:
    favourites = AsyncMock(spec=FavouriteService)
    collections = AsyncMock(spec=CollectionService)
    collections.list_owned.return_value = EMPTY
    app = bot_application(favourites=favourites, collections=collections)
    screen = SaveBuildScreen(app, 1, 42, bookmarked=False)
    with patch.object(library, "_acting", AsyncMock(return_value=app)):
        async with stage(screen) as ui:
            await ui.press("bookmark")
            favourites.save.assert_awaited_once_with(42)
            await ui.press("bookmark")
            favourites.remove.assert_awaited_once_with(42)
            ui.assert_within_limits()


async def test_discovery_and_saved_searches_fit_alongside_builds() -> None:
    builds = tuple(
        PublicBuildSummary.from_build(Door(id=i, submission_status=BuildStatus.APPROVED)) for i in range(1, 6)
    )
    async with stage(SimilarScreen(42, builds)) as ui:
        ui.assert_within_limits()
    favourites = AsyncMock(spec=FavouriteService)
    favourites.page.return_value = Page(builds[:4], 5, None, None)
    app = bot_application(favourites=favourites, collections=AsyncMock(spec=CollectionService))
    screen = LibraryScreen(app, 1, None, tuple((i, f"width:{i}") for i in range(1, 7)))
    async with stage(screen) as ui:
        assert ui.is_visible("build-4")
        assert ui.is_visible(selector='Button[custom_id="ui:/saved-search/1"]')
        ui.assert_within_limits()


async def test_an_opened_collection_returns_to_the_list_through_one_back() -> None:
    build = PublicBuildSummary.from_build(Door(id=3, submission_status=BuildStatus.APPROVED))
    summary = CollectionSummary(
        UUID(int=1), "Fast doors", CollectionVisibility.PRIVATE, 1, None, None, datetime.now(UTC), 1, (), None
    )
    detail = CollectionDetail(**vars(summary), entries=(CollectionItem(UUID(int=2), None, None, build),), owned=True)
    favourites = AsyncMock(spec=FavouriteService)
    favourites.page.return_value = EMPTY
    collections = AsyncMock(spec=CollectionService)
    collections.list_owned.return_value = Page((summary,), 1, None, None)
    collections.get.return_value = detail
    screen = LibraryScreen(bot_application(favourites=favourites, collections=collections), 1, None, ())
    async with stage(screen) as ui:
        await ui.press("library-tabs.collections")
        await ui.select("collections.open", [str(summary.id)])
        assert ui.is_visible("build-3")
        await ui.press("back")
        assert ui.is_visible("collections.open")
        assert not ui.is_visible("back")
