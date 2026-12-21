"""The build card beside an editor's controls."""

from collections.abc import Awaitable, Callable
from typing import override

import squid_ui as ui
from squid.bot.routes import AppRequest
from squid.core.i18n import tr
from squid_ui.ext.discord import ScreenNode
from squid_ui.ext.discord.target_types import ComponentsV2Target


class LiveCard(ui.Component[ComponentsV2Target, AppRequest]):
    """A build card drawn again whenever `draw` reads an answer that changes.

    The previous card stays up while the next one is drawn, or if drawing it fails.
    """

    def __init__(self, draw: Callable[[], Awaitable[ScreenNode]]) -> None:
        self.draw = draw

    @ui.resource
    async def card(self) -> ScreenNode:
        return await self.draw()

    @override
    def render(self) -> tuple[ScreenNode, ...]:
        latest = self.card.latest_ready
        if isinstance(self.card.status, ui.resources.Failed):
            if latest is None:
                return (ui.note(tr(t"draft-editor-preview-failed = The preview could not be drawn.")),)
            stale = tr(t"draft-editor-preview-stale = Could not refresh the preview. Showing the previous card.")
            return (ui.note(stale), latest.value)
        if latest is None:
            return (ui.status(tr(t"draft-editor-preview-loading = Drawing the preview…")),)
        return (latest.value,)
