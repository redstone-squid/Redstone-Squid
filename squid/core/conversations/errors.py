"""Conversation errors."""

from squid.core.errors import ConflictError
from squid.core.i18n import tr


class AwaitingStaffError(ConflictError):
    """A participant has sent `UNANSWERED_LIMIT` messages in a row; staff must write next."""

    default_message = tr(t"conversation-awaiting-staff = Wait for staff to reply before sending another message.")
    default_title = tr(t"conversation-awaiting-staff-title = Waiting for staff")
