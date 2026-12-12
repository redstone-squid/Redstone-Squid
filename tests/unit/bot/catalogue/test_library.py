"""Personal collection and discovery surfaces."""

from unittest.mock import AsyncMock, patch

import pytest

from squid.bot.catalogue.discovery import SimilarScreen
from squid.bot.catalogue.library import LibraryScreen
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Door
from squid.core.collections.favourites import FavouriteService
from squid.core.pagination import Page
from squid_ui.ext.discord.testing import stage
from tests.support.services import bot_application

pytestmark = pytest.mark.usefixtures("discord_screen_context")


async def test_bookmark_can_be_undone_in_place() -> None:
    favourites = AsyncMock(spec=FavouriteService)
    screen = LibraryScreen(1, None, 42)
    screen.page = Page((), 0, None, None)
    with patch.object(LibraryScreen, "_acting", AsyncMock(return_value=bot_application(favourites=favourites))):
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
    screen = LibraryScreen(1, None, None)
    screen.page = Page(builds[:4], 4, None, None)
    screen.searches = tuple((i, f"width:{i}") for i in range(1, 7))
    async with stage(screen) as ui:
        assert ui.is_visible(selector='Button[custom_id="ui:/saved-search/1"]')
        ui.assert_within_limits()
