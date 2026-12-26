"""Notification materialization matching contracts."""

import re
from typing import cast

from sqlalchemy import CheckConstraint
from sqlalchemy.dialects.postgresql import dialect

from squid.core.notifications.domain import NotificationKind, SubscriptionKind
from squid.core.notifications.models import InboxNotification, NotificationSubscription
from squid.core.persistence.types import StrEnumText
from tests.support.schema import model_table


def test_persisted_kind_checks_are_total_over_domain_enums() -> None:
    constraints = {
        constraint.name: str(constraint.sqltext)
        for model in (InboxNotification, NotificationSubscription)
        for constraint in model_table(model).constraints
        if constraint.name is not None and isinstance(constraint, CheckConstraint)
    }

    assert set(re.findall(r"'([^']+)'", constraints["notifications_kind_check"])) == {
        kind.value for kind in NotificationKind
    }
    assert set(re.findall(r"'([^']+)'", constraints["notification_subscriptions_kind_check"])) == {
        kind.value for kind in SubscriptionKind
    }


def test_persisted_kinds_are_mapped_back_to_domain_enums() -> None:
    notification_type = cast(StrEnumText[NotificationKind], InboxNotification.kind.type)
    subscription_type = cast(StrEnumText[SubscriptionKind], NotificationSubscription.kind.type)

    assert notification_type.process_result_value("build_confirmed", dialect()) is NotificationKind.BUILD_CONFIRMED
    assert subscription_type.process_result_value("creator", dialect()) is SubscriptionKind.CREATOR
