"""Look up what a bot action does."""

from typing import TYPE_CHECKING, override

import squid_ui as ui
from squid.bot.app import RedstoneSquid
from squid.bot.lookup import pick
from squid.bot.routes import AppContent, AppRequest
from squid.bot.ui import tr
from squid.core.permissions.domain import CATALOGUE
from squid.core.suggestions.domain import Suggestion
from squid_ui.ext.discord import ActionEvent, PressEvent
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.access.screen import AccessScreen


class ReferenceTab(ui.Component[ComponentsV2Target, AppRequest]):
    """Look up what a bot action does, for viewers who cannot inspect members."""

    _action: str | None = ui.state(None)

    def __init__(self, access: AccessScreen) -> None:
        self._access = access

    async def reload(self) -> None:
        """Nothing to load: the catalogue is static."""

    @override
    def render(self) -> AppContent:
        return (
            ui.actions(
                ui.action(tr(t"access-find = Find a bot action"), self._choose, key="find"),
                key="find-controls",
                overflow="menu",
            ),
            self._action and ui.note(CATALOGUE[self._action].description),
        )

    async def _choose(self, event: PressEvent[RedstoneSquid]) -> None:
        async def selected(_event: ActionEvent, item: Suggestion) -> None:
            self._action = item.value

        await pick(event, "permission_nodes", tr(t"access-find = Find a bot action"), selected)
