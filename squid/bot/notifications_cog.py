"""Slash-only notification management and durable Discord DM delivery."""

import logging
from typing import TYPE_CHECKING, Any, Self, override

import anyio
import discord

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.i18n import to_locale_str
from squid.bot.notification_text import notification_lines
from squid.bot.notifications_view import notification_action
from squid.bot.settings.personal import PersonalSettings
from squid.bot.submission.build_card import resolve_build_media
from squid.bot.ui import render_payload
from squid.core.actors import ActingContext, UserActor
from squid.core.builds.domain import BuildStatus
from squid.core.i18n import DEFAULT_LOCALE, localization_for, tr
from squid.core.notifications import PendingNotificationDelivery
from squid.core.notifications.domain import NotificationKind
from squid.core.worker_context import worker_execution
from squid.runtime import JobHandle
from squid_i18n import Localization, Text, localization_scope
from squid_ui.ext.discord import Cog, Request
from squid_ui.ext.discord.messages.payload import MessagePayload

logger = logging.getLogger(__name__)

DELIVERY_BATCH_SIZE = 20
DELIVERY_TIMEOUT_SECONDS = 30
THUMBNAIL_TIMEOUT_SECONDS = 5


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
                        dm = await self.bot.create_dm(discord.Object(delivery.discord_id))
                        payload = render_delivery(
                            delivery,
                            self.bot.notification_site_url,
                            localization=await self._recipient_localization(delivery),
                            commands=self.bot.tree,
                            thumbnail=await self._thumbnail(context, delivery),
                        )
                        nonce = str(delivery.nonce.int & ((1 << 63) - 1))
                        await sd.delivery.send_to(dm, nonce=nonce)(payload)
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

    async def _recipient_localization(self, delivery: PendingNotificationDelivery) -> Localization:
        """Use the language chosen in personal settings, else the one the recipient's client last used."""
        recipient = ActingContext.direct(UserActor(discord_user_id=delivery.discord_id))
        return localization_for(await self.bot.open(recipient).settings.personal_locale(), delivery.dm_locale)

    async def _thumbnail(self, context: ActingContext, delivery: PendingNotificationDelivery) -> str | None:
        """Find an image of an approved build, or give up so the message still goes out."""
        build = delivery.message.build
        if build is None:
            return None
        application = self.bot.open(context)
        try:
            with anyio.fail_after(THUMBNAIL_TIMEOUT_SECONDS):
                current = await application.builds.get(build.id)
                if current is None or current.submission_status is not BuildStatus.APPROVED:
                    return None
                thumbnail, _ = await resolve_build_media(
                    current, self.bot.media_previews, application.published_build_media
                )
                return thumbnail
        except Exception:
            logger.warning("Could not find an image of build %s for a notification", build.id, exc_info=True)
            return None


_TONES = {
    NotificationKind.BUILD_CONFIRMED: ui.Tone.SUCCESS,
    NotificationKind.BUILD_DENIED: ui.Tone.DANGER,
    NotificationKind.RECORD_GAINED: ui.Tone.SUCCESS,
}


def render_delivery(
    delivery: PendingNotificationDelivery,
    site_url: str | None,
    *,
    localization: Localization | None = None,
    commands: sd.CommandTree[Any] | None = None,
    thumbnail: str | None = None,
) -> MessagePayload:
    """Render a delivery as a card with buttons to its subject and its page on the site.

    Staff-review notifications get no site link, since staff review in Discord. With `commands`,
    the footer mentions `/notifications` as a clickable command.
    """
    with localization_scope(localization or localization_for(DEFAULT_LOCALE)):
        message = delivery.message
        headline, *details = notification_lines(message)
        name = "notifications"
        notifications = sd.CommandTree.unknown(name) if commands is None else commands.mention(name)
        # A direct message outlives any screen, so its buttons only go to routes and links.
        buttons: list[ui.semantic.Link | ui.semantic.Action] = []
        if action := notification_action(message):
            buttons.append(action)
        if site_url and message.kind is not NotificationKind.STAFF_BUILD_SUBMITTED and (href := message.href):
            buttons.append(
                ui.link(
                    tr(t"notifications-view-on-site = View on the website"), f"{site_url.rstrip('/')}{href}", key="site"
                )
            )
        return render_payload(
            [
                ui.section(
                    ui.paragraph(Text.join("\n", details)).truncate() if details else None,
                    ui.note(tr(t"notifications-manage-hint = Manage with {notifications}")),
                    title=ui.heading(headline),
                    accent=_TONES.get(message.kind, ui.Tone.INFO),
                    thumbnail=thumbnail,
                ),
                ui.actions(*buttons, key="open", overflow="menu") if buttons else None,
            ]
        )


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    await bot.add_cog(NotificationCog(bot))
