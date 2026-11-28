"""Suggestion provider over the caller's own notification subscriptions."""

from collections.abc import Sequence
from typing import Protocol

from squid.core.actors import ActingContext
from squid.core.notifications.models import NotificationSubscription
from squid.core.suggestions.application import Candidate
from squid.core.suggestions.application.registry import SuggestionSource
from squid.core.suggestions.domain import SuggestionRequest, ValueType, Visibility


class AccountSubscriptions(Protocol):
    """Read the subscriptions an account owns."""

    async def subscriptions(self, *, context: ActingContext) -> Sequence[NotificationSubscription]: ...


class SubscriptionProvider:
    """Suggest the caller's subscriptions so unfollowing does not require reading an id back.

    The transport must set the viewer from the authenticated account. This provider
    filters by that account ID and returns no candidates when it is absent.
    """

    def __init__(self, notifications: AccountSubscriptions) -> None:
        self._notifications = notifications

    async def candidates(self, request: SuggestionRequest) -> tuple[Candidate, ...]:
        account_id = request.viewer.linked_account_id
        if account_id is None:
            return ()
        return tuple(
            Candidate.create(
                str(subscription.id),
                label=f"#{subscription.id} · {subscription.kind.value}",
                description=_target(subscription),
                kind="subscription",
            )
            for subscription in await self._notifications.subscriptions(context=ActingContext.for_actor(request.viewer))
        )


def _target(subscription: NotificationSubscription) -> str | None:
    if (subject := subscription.creator_id or subscription.record_id) is not None:
        return str(subject)
    if subscription.record_filter is None:
        return None
    return ", ".join(f"{name}={value}" for name, value in sorted(subscription.record_filter.as_dict().items()))


def notification_sources(notifications: AccountSubscriptions | None) -> tuple[SuggestionSource, ...]:
    if notifications is None:
        return ()
    return (
        SuggestionSource(
            id="notification_subscriptions",
            provider=SubscriptionProvider(notifications),
            visibility=Visibility.VIEWER_SCOPED,
            value_type=ValueType.INTEGER,
            kind_label="subscription",
        ),
    )
