"""Open screens by address, and act on the screen you have open."""

import logging
from typing import TYPE_CHECKING, Self
from uuid import UUID

import anyio
from discord import app_commands

import squid_ui.ext.discord as sd
from squid.bot.accounts.creator_page import CreatorPage
from squid.bot.accounts.workspace import AccountWorkspace
from squid.bot.actors import user_install_only
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.navigation.screen_input import ADD, COMPARE, deliver
from squid.bot.settings.personal import PersonalSettings, open_server_settings
from squid.bot.submission.ui.saved_drafts import SavedDraftsScreen
from squid.bot.ui import text_node
from squid.bot.utils.autocomplete import (
    AUTOCOMPLETE_CHOICE_LIMIT,
    CHOICE_NAME_LIMIT,
    RESPONSE_BUDGET_SECONDS,
    BotInteraction,
    suggest,
)
from squid.core.i18n import tr
from squid.core.suggestions.application import Candidate, rank
from squid_i18n import resolve_text
from squid_ui.ext.discord import Cog, CommandResult, Option, Request, Response
from squid_ui.routing import InvalidAddress

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

logger = logging.getLogger(__name__)

_DESTINATIONS = (
    (tr(t"open-account = Your account"), AccountWorkspace.open_account.address()),
    (tr(t"open-drafts = Your drafts"), SavedDraftsScreen.open_drafts.address()),
    (tr(t"open-builds = Browse builds"), BuildBrowseScreen.open_index.address()),
    (tr(t"open-settings = Your settings"), PersonalSettings.open.address()),
)
_SERVER_SETTINGS = (tr(t"open-server-settings = Server settings"), open_server_settings.address())


async def destination_choices(interaction: BotInteraction, current: str) -> list[app_commands.Choice[str]]:
    """Main screens matching `current`, then builds and creators by name."""
    localization = (await sd.request(interaction)).localization
    in_server = interaction.guild_id is not None and not user_install_only(interaction)
    destinations = (*_DESTINATIONS, _SERVER_SETTINGS) if in_server else _DESTINATIONS
    candidates = [
        Candidate.create(address, resolve_text(label, localization).plain()) for label, address in destinations
    ]
    choices = [(match.label, match.value) for match in rank(current, candidates, limit=AUTOCOMPLETE_CHOICE_LIMIT)]
    if current.strip():
        registry = interaction.client.current_application().suggestions.registry
        try:
            with anyio.move_on_after(RESPONSE_BUDGET_SECONDS):
                builds = await suggest(interaction, registry.resolve("builds"), current, {})
                choices += [
                    (m.label, BuildBrowseScreen.open_detail.address(build_id=int(m.value))) for m in builds.items
                ]
                creators = await suggest(interaction, registry.resolve("creator_profiles"), current, {})
                choices += [(m.label, CreatorPage.open.address(public_id=UUID(m.value))) for m in creators.items]
        except Exception:
            logger.exception("Destination autocomplete failed", extra={"current": current})
    return [
        app_commands.Choice(name=label[:CHOICE_NAME_LIMIT], value=address)
        for label, address in choices[:AUTOCOMPLETE_CHOICE_LIMIT]
    ]


class NavigationCommands(Cog):
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=tr(t"command-open-name = open"),
        description=tr(t"command-open-help = Open a screen, such as your drafts or a build by name."),
        defer="private",
        options={
            "address": Option(
                name=tr(t"command-open-address-name = address"),
                description=tr(
                    t"command-open-address-help = A screen or build name, or an address such as /builds/123."
                ),
                autocomplete=destination_choices,
            )
        },
    )
    async def open_screen(self, request: Request[Self, RedstoneSquid], address: str) -> CommandResult:
        address = address.strip()
        router = request.client.ui_router
        try:
            match = router.resolve(address if address.startswith("/") else f"/{address}")
        except InvalidAddress:
            # A typed name opens its best match, as if the reader had picked it.
            best = None if request.interaction is None else await destination_choices(request.interaction, address)
            if not best:
                return Response(
                    text_node(
                        tr(
                            t"navigation-invalid-address = Nothing matches that. Try a build name, /builds, or /account."
                        )
                    ),
                    audience="personal",
                )
            match = router.resolve(best[0].value)
        return await router.dispatch(request, match)

    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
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
        nothing_open = tr(
            t"add-no-target = Nothing open in this channel takes additions. Open a draft or build editor first."
        )
        return await deliver(ADD, request, value, target, nothing_open=nothing_open)

    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=COMPARE.name,
        description=tr(t"command-compare-help = Compare the build whose records you have open with another build."),
        defer="private",
        options={
            "build": Option(
                name=tr(t"command-compare-build-name = build"),
                description=tr(t"command-compare-build-help = The build to compare with. Pick one or type its name."),
                autocomplete=COMPARE.choices,
            ),
            "target": Option(
                name=COMPARE.target_option,
                description=tr(
                    t"command-compare-target-help = Which open records to compare in. Leave empty for the latest."
                ),
                autocomplete=COMPARE.target_choices,
            ),
        },
    )
    async def compare(
        self, request: Request[Self, RedstoneSquid], build: str, target: str | None = None
    ) -> CommandResult:
        nothing_open = tr(t"compare-no-target = Open a build's records first, then compare it with another build.")
        return await deliver(COMPARE, request, build, target, nothing_open=nothing_open)


async def setup(bot: RedstoneSquid) -> None:
    await bot.add_cog(NavigationCommands(bot))
