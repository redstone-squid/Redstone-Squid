"""Errors about creators, credited names and suggestions."""

from datetime import datetime
from uuid import UUID

from squid.core.errors import AuthorizationError, ConflictError, ErrorCode, JSONValue, NotFoundError, ValidationError
from squid.core.i18n import tr
from squid_i18n import md_tr


class CreatorNotFoundError(NotFoundError):
    default_message = tr(t"creators-not-found = Creator not found.")
    default_title = tr(t"creators-not-found-title = Creator not found")
    default_code = ErrorCode.CREATOR_NOT_FOUND
    default_resource = "creator"

    def __init__(self, public_id: UUID | None = None) -> None:
        super().__init__(context={} if public_id is None else {"creator_id": str(public_id)})


class CreditedNameNotFoundError(NotFoundError):
    """No build credits a name with this ID or spelling."""

    default_message = tr(
        t"accounts-errors-no-build-credits-a-creator-by-that = No build credits a creator by that name."
    )
    default_title = tr(t"accounts-creator-name-not-found = Creator name not found")
    default_code = ErrorCode.CREDITED_NAME_NOT_FOUND
    default_resource = "credited_name"
    default_end_user_action = tr(
        t"accounts-creator-name-check = Check the spelling against the creator list on a build you worked on."
    )

    def __init__(self, alias: int | str) -> None:
        context: dict[str, JSONValue] = {"name_id": alias} if isinstance(alias, int) else {"name": alias}
        super().__init__(context=context, public_context=context)
        self.alias = alias


class ClaimedCreatorError(AuthorizationError):
    """Someone other than the owner asked to change a claimed page's details."""

    default_message = tr(t"creators-claimed = Only this person can change their page.")
    default_code = ErrorCode.CREATOR_CLAIMED
    default_resource = "creator"


class BothCreatorsClaimedError(ConflictError):
    """Merging two claimed creators would merge two accounts, which needs proof of both."""

    default_message = tr(t"creators-both-claimed = Both have accounts. The owner can merge them in account settings.")
    default_code = ErrorCode.CREATOR_CLAIMED
    default_resource = "creator"


class ChannelNotFoundError(ValidationError):
    """YouTube has no such channel."""

    default_resource = "creator"

    def __init__(self, handle: str) -> None:
        super().__init__(tr(t"creators-no-channel = YouTube has no channel at {handle}."))


class HandleRemovedError(ValidationError):
    """The person asked us not to keep this handle."""

    default_message = tr(t"creators-handle-removed = This account or link cannot be added.")
    default_resource = "creator"


class HandleTakenError(ConflictError):
    """Another creator already has this stable ID. Only staff see who."""

    default_code = ErrorCode.CREATOR_HANDLE_TAKEN
    default_resource = "creator"

    def __init__(self, value: str, holder: str) -> None:
        super().__init__(
            md_tr(t"creators-handle-taken = {value} already belongs to {holder}. Merge the two pages instead.")
        )


class SuggestionNotFoundError(NotFoundError):
    default_message = tr(t"creators-suggestion-not-found = This suggestion is gone or already settled.")
    default_code = ErrorCode.CREATOR_SUGGESTION_NOT_FOUND
    default_resource = "creator_suggestion"


class TooManySuggestionsError(ConflictError):
    default_message = tr(t"creators-too-many-suggestions = You have too many suggestions in review.")
    default_code = ErrorCode.CREATOR_SUGGESTION_LIMIT
    default_resource = "creator_suggestion"


class OwnerAnswerPendingError(ConflictError):
    """The owner of a claimed page has not said yet whether another page is also them."""

    default_code = ErrorCode.CREATOR_OWNER_ANSWER_PENDING
    default_resource = "creator_suggestion"

    def __init__(self, due: datetime) -> None:
        date = due.date().isoformat()
        super().__init__(
            md_tr(t"creators-owner-answer-pending = The owner can answer until {date}."),
            public_context={"due": due.isoformat()},
        )


class CreditOwnedError(ConflictError):
    """A selected credit belongs to another creator, which approving would take it from."""

    default_code = ErrorCode.CREDIT_OWNED
    default_resource = "creator_suggestion"

    def __init__(self, name: str, holder: str | None) -> None:
        self.holder = holder
        message = (
            md_tr(t"creators-credit-owned = A selected {name} credit belongs to someone else. Confirm to move it.")
            if holder is None
            else md_tr(t"creators-credit-owned-by = A selected {name} credit belongs to {holder}. Confirm to move it.")
        )
        super().__init__(message)
