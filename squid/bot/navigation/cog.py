"""Open screens by address, and add to the screen you have open."""

from typing import TYPE_CHECKING, Self

import squid_ui.ext.discord as sd
from squid.bot.navigation.screen_input import ADD, add_to_screen
from squid.bot.ui import text_node
from squid.core.i18n import tr
from squid_ui.ext.discord import Cog, CommandResult, Option, Request, Response
from squid_ui.routing import InvalidAddress

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


class NavigationCommands(Cog):
    @sd.command(
        name=tr(t"command-open-name = open"),
        description=tr(t"command-open-help = Open a screen address, such as /builds/123 or /account."),
        defer="private",
        options={
            "address": Option(
                name=tr(t"command-open-address-name = address"),
                description=tr(t"command-open-address-help = A screen address, such as /builds/123."),
            )
        },
    )
    async def open_screen(self, request: Request[Self, RedstoneSquid], address: str) -> CommandResult:
        address = address.strip()
        if not address.startswith("/"):
            address = f"/{address}"
        router = request.client.ui_router
        try:
            match = router.resolve(address)
        except InvalidAddress:
            return Response(
                text_node(
                    tr(
                        t"navigation-invalid-address = That screen address is invalid. Try /builds, /drafts, or /account."
                    )
                ),
                audience="personal",
            )
        return await router.dispatch(request, match)

    @sd.command(
        name=ADD.name,
        description=tr(t"command-add-help = Add something to the screen you have open, such as a pattern to a draft."),
        defer="private",
        options={
            "value": Option(
                name=tr(t"command-add-value-name = value"),
                description=tr(t"command-add-value-help = What to add. Pick a suggestion or type a name."),
                autocomplete=ADD.choices,
            ),
            "target": Option(
                name=ADD.target_option,
                description=tr(t"command-add-target-help = Which open screen to add to. Leave empty for the latest."),
                autocomplete=ADD.target_choices,
            ),
        },
    )
    async def add(self, request: Request[Self, RedstoneSquid], value: str, target: str | None = None) -> CommandResult:
        return await add_to_screen(request, value, target)


async def setup(bot: RedstoneSquid) -> None:
    await bot.add_cog(NavigationCommands(bot))
