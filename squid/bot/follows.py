"""Follow the creator or record currently being viewed."""

from functools import partial

import squid_ui as ui
from squid.bot.accounts.identity import ensure_account
from squid.bot.routes import AppRequest
from squid.bot.ui import tr
from squid.core.edits.domain import EditCommand, EditTarget, EditValues, Revision
from squid.core.notifications.domain import SubscriptionKind, SubscriptionTarget
from squid.core.notifications.edits import SUBSCRIPTIONS_EDIT, SubscriptionTargetValues


def follow_control(target: SubscriptionTarget) -> ui.semantic.Action[AppRequest]:
    if target.kind is SubscriptionKind.BUILD_SEARCH:
        return ui.action(tr(t"catalogue-save-search = Save search"), partial(_follow, target), key="save-search")
    return ui.action(
        tr(t"context-follow-creator = Follow creator")
        if target.kind is SubscriptionKind.CREATOR
        else tr(t"context-follow-record = Follow record"),
        partial(_follow, target),
        key="follow",
    )


async def _follow(target: SubscriptionTarget, event: ui.PressEvent[AppRequest]) -> None:
    bot = event.context.client
    account_id = await ensure_account(event.context)
    application = bot.application_for(await bot.actors.resolve(event.context, refresh=True))
    _existing, revision = await application.notifications.subscription_snapshot(target)
    await application.edits.execute(
        EditCommand(
            SUBSCRIPTIONS_EDIT,
            (Revision(EditTarget.notification_settings(account_id), revision),),
            EditValues.of({"create": SubscriptionTargetValues.of(target).model_dump(mode="json")}),
        )
    )
    notifications = event.context.mention("notifications")
    if target.kind is SubscriptionKind.BUILD_SEARCH:
        preferences = await application.notifications.preferences()
        await event.notice(
            tr(t"catalogue-search-alert = Saved. You'll hear about new matches.")
            if preferences.web_enabled or (preferences.dm_enabled and preferences.dm_suspended_at is None)
            else tr(t"catalogue-search-muted = Saved. Turn on alerts in {notifications}.")
        )
        return
    await event.notice(tr(t"context-follow-saved = Following. Manage your follows in {notifications}."))
