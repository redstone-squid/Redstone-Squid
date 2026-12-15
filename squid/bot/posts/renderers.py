"""Renderers deciding what each kind of resource shows in Discord."""

from collections.abc import Sequence, Set
from typing import TYPE_CHECKING, final, override

import discord

import squid_ui as ui
from squid.bot.i18n import publication_localization
from squid.bot.posts.renderer import DesiredPost, PostRenderer
from squid.bot.submission.build_card import render_build_card
from squid.bot.ui import render_payload, tr
from squid.core.builds.domain import BuildStatus
from squid.core.posts.domain import ResourceKind
from squid_i18n import Localization, localization_scope
from squid_ui.ext.discord.messages.payload import MessagePayload

if TYPE_CHECKING:
    import squid.bot.app


@final
class BuildCardRenderer[BotT: squid.bot.app.RedstoneSquid](PostRenderer):
    """Publish a approved build's card to every guild's builds channel.

    Only approved builds are published here. A pending build is shown by its review
    session instead, and a denied one is shown nowhere, so both answer with an empty
    set and the reconciler removes whatever is left over.
    """

    resource_kind: ResourceKind = "build"
    repost_if_deleted: bool = False
    """A moderator deleting a build card meant to remove it, not to trigger a repost."""

    def __init__(self, bot: BotT) -> None:
        self.bot = bot

    @override
    async def desired(self, resource_key: str, live_channels: Set[int]) -> Sequence[DesiredPost] | None:
        application = self.bot.current_application()
        build = await application.build_queries.get(int(resource_key))
        if build is None:
            return None
        if build.submission_status != BuildStatus.APPROVED:
            return ()

        assert build.id is not None
        # Imported here because the catalogue imports squid.bot.app, which imports this module.
        from squid.bot.catalogue.browse import BuildCreatorsScreen
        from squid.bot.catalogue.build_feedback import BuildReportScreen, BuildVersionsScreen

        actions = ui.actions(
            bool(build.credits)
            and ui.routed_action(
                tr(t"build-post-creators = Creators"),
                BuildCreatorsScreen.open.custom_id(build_id=build.id),
                key="creators",
            ),
            ui.routed_action(
                tr(t"build-post-versions = Versions"),
                BuildVersionsScreen.open.custom_id(build_id=build.id),
                key="versions",
            ),
            ui.routed_action(
                tr(t"build-post-report = Report"),
                BuildReportScreen.open.custom_id(build_id=build.id),
                key="report",
            ),
            key="build-post-actions",
            overflow="menu",
        )
        channels = await application.settings.publication_channels((guild.id for guild in self.bot.guilds), "Builds")
        payloads: dict[Localization, MessagePayload] = {}
        posts: list[DesiredPost] = []
        for channel_id, (guild_id, locale) in channels.items():
            localization = publication_localization(self.bot, guild_id, locale)
            if localization not in payloads:
                with localization_scope(localization):
                    card = await render_build_card(
                        build,
                        self.bot.media_previews,
                        schematic_summaries=application.schematic_summaries,
                        published_media=application.published_build_media,
                    )
                    payloads[localization] = render_payload([card, actions], localization=localization)
            posts.append(
                DesiredPost(
                    channel_id=channel_id, guild_id=guild_id, surface="build_card", payload=payloads[localization]
                )
            )
        return posts

    @override
    async def after_send(self, resource_key: str, message: discord.Message) -> None:
        return None
