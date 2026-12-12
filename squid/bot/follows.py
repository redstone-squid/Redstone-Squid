"""Follow the creator or record currently being viewed."""

from functools import partial
from typing import TYPE_CHECKING, cast

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import with_account
from squid.bot.ui import tr
from squid.core.edits.domain import EditCommand, EditValues, Revision
from squid.core.notifications.domain import SubscriptionKind, SubscriptionTarget
from squid.core.notifications.edits import SUBSCRIPTIONS_EDIT, SubscriptionTargetValues, notification_target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


def follow_control(target: SubscriptionTarget) -> sl.semantic.Action[sd.Request]:
    if target.kind is SubscriptionKind.BUILD_SEARCH:
        return sl.action(tr(t"catalogue-save-search = Save search"), partial(_follow, target), key="save-search")
    return sl.action(
        tr(t"context-follow-creator = Follow creator")
        if target.kind is SubscriptionKind.CREATOR
        else tr(t"context-follow-record = Follow record"),
        partial(_follow, target),
        key="follow",
    )


async def _follow(target: SubscriptionTarget, event: sd.PressEvent) -> None:
    bot = cast("RedstoneSquid", event.context.client)

    async def save(source: sd.ActionEvent, account_id: int) -> None:
        application = bot.application_for(await bot.actors.resolve(source.context, refresh=True))
        _existing, revision = await application.notifications.subscription_snapshot(target)
        await application.edits.execute(
            EditCommand(
                SUBSCRIPTIONS_EDIT,
                (Revision(notification_target(account_id), revision),),
                EditValues.of({"create": SubscriptionTargetValues.of(target).model_dump(mode="json")}),
            )
        )
        if target.kind is SubscriptionKind.BUILD_SEARCH:
            preferences = await application.notifications.preferences()
            await source.notice(
                tr(t"catalogue-search-alert = Saved. You'll hear about new matches.")
                if preferences.web_enabled or (preferences.dm_enabled and preferences.dm_suspended_at is None)
                else tr(t"catalogue-search-muted = Saved. Turn on alerts in /notifications.")
            )
            return
        await source.notice(tr(t"context-follow-saved = Following. Manage your follows in /notifications."))

    await with_account(event, save)
