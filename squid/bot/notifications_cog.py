"""Slash-only notification management and durable Discord DM delivery."""

import logging
from typing import TYPE_CHECKING, Any, Self, override

import anyio
import discord

import squid_ui.ext.discord as sd
from squid.bot.i18n import to_locale_str
from squid.bot.notification_text import notification_details
from squid.bot.notifications_view import notification_action
from squid.bot.settings.personal import PersonalSettings
from squid.core.actors import ActingContext
from squid.core.i18n import DEFAULT_LOCALE, localization_for, tr
from squid.core.notifications import PendingNotificationDelivery
from squid.core.notifications.domain import NotificationKind
from squid.core.worker_context import worker_execution
from squid.runtime import JobHandle
from squid_i18n import Text, discord_text, md_tr, resolve_text
from squid_ui.content.text import localization_scope
from squid_ui.ext.discord import Cog, Request

logger = logging.getLogger(__name__)

DELIVERY_BATCH_SIZE = 20
DELIVERY_TIMEOUT_SECONDS = 30


if TYPE_CHECKING:
    import squid.bot.app


class NotificationCog(Cog["squid.bot.app.RedstoneSquid"]):
    """Manage notification state and deliver queued DMs without prefix commands."""

    def __init__(self, bot: squid.bot.app.RedstoneSquid) -> None:
        super().__init__(bot)
        self._delivery_task: JobHandle | None = None

    @override
    async def cog_load(self) -> None:
        self._delivery_task = self.bot.background_tasks.start_periodic(
            self.process_deliveries,
            name="notification-deliveries",
            interval=15,
        )

    @override
    async def cog_unload(self) -> None:
        if self._delivery_task is not None:
            await self.bot.background_tasks.cancel(self._delivery_task)

    @discord.app_commands.allowed_installs(guilds=True, users=True)
    @discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=to_locale_str(tr(t"command-notifications-name = notifications")),
        defer="private",
        description=to_locale_str(
            tr(t"notifications-channel-preferences = Open your inbox, follows, and delivery preferences")
        ),
    )
    async def notifications(self, request: Request[Self, squid.bot.app.RedstoneSquid]) -> PersonalSettings:
        """Open the Notifications tab of personal settings."""
        return await PersonalSettings.open(request, tab="notifications")

    async def process_deliveries(self, context: ActingContext) -> None:
        """Drain a bounded DM batch; retry ambiguous failures and suspend explicit forbiddens."""
        await self.bot.wait_until_ready()
        notifications = self.bot.open(context).notifications
        for _ in range(DELIVERY_BATCH_SIZE):
            # Reserve only work we can send now; queued claims could expire while
            # earlier sends wait on Discord, allowing another worker to send them.
            deliveries = await notifications.claim_deliveries(limit=1)
            if not deliveries:
                break
            delivery = deliveries[0]
            with worker_execution("notification-deliveries", delivery.claim_token) as attempt:
                try:
                    with anyio.fail_after(DELIVERY_TIMEOUT_SECONDS):
                        user = self.bot.get_user(delivery.discord_id) or await self.bot.fetch_user(delivery.discord_id)
                        action = notification_action(delivery.message)
                        content = render_delivery(delivery, self.bot.notification_site_url, commands=self.bot.tree)
                        nonce = str(delivery.nonce.int & ((1 << 63) - 1))
                        if action is None:
                            await user.send(content, allowed_mentions=discord.AllowedMentions.none(), nonce=nonce)
                        else:
                            view = discord.ui.LayoutView(timeout=None)
                            view.add_item(discord.ui.TextDisplay(content))
                            view.add_item(
                                discord.ui.ActionRow(
                                    discord.ui.Button(
                                        label=resolve_text(action.label, localization_for(DEFAULT_LOCALE)).plain(),
                                        custom_id=action.route_id,
                                    )
                                )
                            )
                            await user.send(
                                view=view,
                                allowed_mentions=discord.AllowedMentions.none(),
                                nonce=nonce,
                            )
                except discord.Forbidden as error:
                    await self.bot.open(attempt).notifications.suspend_dm(delivery, error)
                except Exception as error:
                    if isinstance(error, TimeoutError):
                        error = TimeoutError("Discord notification delivery timed out")
                    dead_lettered = await self.bot.open(attempt).notifications.fail_delivery(delivery, error)
                    if dead_lettered:
                        logger.exception(
                            "Dead-lettered a Discord notification DM",
                            extra={"squid.notification.delivery_id": delivery.id},
                        )
                else:
                    await self.bot.open(attempt).notifications.complete_delivery(delivery)


def render_delivery(
    delivery: PendingNotificationDelivery,
    site_url: str | None,
    *,
    locale: str = DEFAULT_LOCALE,
    commands: sd.CommandTree[Any] | None = None,
) -> str:
    """Localize a delivery and append its public link when available.

    Staff-review notifications retain their Discord instructions and do not receive
    a site link, even when `site_url` is configured. With `commands`, the instructions
    mention the commands they name.
    """

    def mention(name: str) -> Text:
        return sd.CommandTree.unknown(name) if commands is None else commands.mention(name)

    localization = localization_for(locale)
    with localization_scope(localization):
        message = delivery.message
        lines = [
            discord_text(
                resolve_text(notification_details(message), localization), escape=discord.utils.escape_markdown
            )
        ]
        if site_url and message.kind is not NotificationKind.STAFF_BUILD_SUBMITTED and (href := message.href):
            lines.append(f"{site_url.rstrip('/')}{href}")
        elif message.build is not None:
            build_id = message.build.id
            lines.append(
                md_tr(
                    t"notifications-open-in-discord = Open it in Discord with `/build browse id:{build_id!s}`."
                ).resolve()
            )
        notifications = mention("notifications")
        lines.extend(
            (
                "",
                discord_text(
                    resolve_text(
                        tr(t"notifications-manage-hint = View your inbox and manage updates with {notifications}."),
                        localization,
                    )
                ),
            )
        )
        return "\n".join(lines)


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    await bot.add_cog(NotificationCog(bot))
