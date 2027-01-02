"""Application errors, shaped for HTTP, Discord, and the CLI alike."""

from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import ClassVar, Self, override

from pydantic import ValidationError as SchemaError

from squid.core.i18n import tr
from squid.core.validation import ValidationIssue, decoder_issue
from squid_i18n import Text, source_text

type JSONValue = bool | int | float | str | Sequence[JSONValue] | Mapping[str, JSONValue] | None


class ErrorCode(StrEnum):
    """Stable machine-readable application error codes."""

    ACCOUNT_ALREADY_LINKED = "ACCOUNT_ALREADY_LINKED"
    ACCOUNT_DELETION_BLOCKED = "ACCOUNT_DELETION_BLOCKED"
    ACCOUNT_IDENTITY_NOT_FOUND = "ACCOUNT_IDENTITY_NOT_FOUND"
    ACCOUNT_NOT_FOUND = "ACCOUNT_NOT_FOUND"
    ALIAS_ALREADY_ADDED = "ALIAS_ALREADY_ADDED"
    ALIAS_IN_USE = "ALIAS_IN_USE"
    BUILD_BUSY = "BUILD_BUSY"
    BUILD_NOT_FOUND = "BUILD_NOT_FOUND"
    COLLECTION_LIMIT = "COLLECTION_LIMIT"
    COLLECTION_ENTRY_LIMIT = "COLLECTION_ENTRY_LIMIT"
    COLLECTION_DUPLICATE_ENTRY = "COLLECTION_DUPLICATE_ENTRY"
    CREATOR_CLAIMED = "CREATOR_CLAIMED"
    CREATOR_HANDLE_TAKEN = "CREATOR_HANDLE_TAKEN"
    CREATOR_NOT_FOUND = "CREATOR_NOT_FOUND"
    CREATOR_OWNER_ANSWER_PENDING = "CREATOR_OWNER_ANSWER_PENDING"
    CREATOR_SUGGESTION_LIMIT = "CREATOR_SUGGESTION_LIMIT"
    CREATOR_SUGGESTION_NOT_FOUND = "CREATOR_SUGGESTION_NOT_FOUND"
    CREDIT_OWNED = "CREDIT_OWNED"
    CREDITED_NAME_NOT_FOUND = "CREDITED_NAME_NOT_FOUND"
    CONFIGURATION_ERROR = "CONFIGURATION_ERROR"
    CONSENT_REQUIRED = "CONSENT_REQUIRED"
    CONSENT_VERSION_STALE = "CONSENT_VERSION_STALE"
    DATA_INTEGRITY_ERROR = "DATA_INTEGRITY_ERROR"
    DOMAIN_ERROR = "DOMAIN_ERROR"
    INFRASTRUCTURE_ERROR = "INFRASTRUCTURE_ERROR"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    IDEMPOTENCY_IN_PROGRESS = "IDEMPOTENCY_IN_PROGRESS"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    INVALID_BUILD = "INVALID_BUILD"
    INVALID_MESSAGE = "INVALID_MESSAGE"
    INVALID_PAGE_CURSOR = "INVALID_PAGE_CURSOR"
    INVALID_QUERY = "INVALID_QUERY"
    INVALID_REQUEST = "INVALID_REQUEST"
    INVALID_STATE = "INVALID_STATE"
    INVALID_ACCOUNT = "INVALID_ACCOUNT"
    INVALID_MERGE_CODE = "INVALID_MERGE_CODE"
    INVALID_PROFILE = "INVALID_PROFILE"
    INVALID_VERIFICATION_CODE = "INVALID_VERIFICATION_CODE"
    INVALID_VERSION = "INVALID_VERSION"
    LAST_IDENTITY = "LAST_IDENTITY"
    LINK_RESERVATION_EXPIRED = "LINK_RESERVATION_EXPIRED"
    INVALID_VOTE_CONFIGURATION = "INVALID_VOTE_CONFIGURATION"
    MESSAGE_NOT_FOUND = "MESSAGE_NOT_FOUND"
    MINECRAFT_ACCOUNT_NOT_FOUND = "MINECRAFT_ACCOUNT_NOT_FOUND"
    MINECRAFT_SERVICE_UNAVAILABLE = "MINECRAFT_SERVICE_UNAVAILABLE"
    NOT_FOUND = "NOT_FOUND"
    PERSISTENCE_ERROR = "PERSISTENCE_ERROR"
    RATE_LIMITED = "RATE_LIMITED"
    RECENT_SIGN_IN_REQUIRED = "RECENT_SIGN_IN_REQUIRED"
    RECORD_NOT_FOUND = "RECORD_NOT_FOUND"
    REVISION_CONFLICT = "REVISION_CONFLICT"
    REVISION_REQUIRED = "REVISION_REQUIRED"
    SCHEMATIC_INVALID = "SCHEMATIC_INVALID"
    SCHEMATIC_NOT_FOUND = "SCHEMATIC_NOT_FOUND"
    SCHEMATIC_RENDER_REFUSED = "SCHEMATIC_RENDER_REFUSED"
    SCHEMATIC_RENDER_UNAVAILABLE = "SCHEMATIC_RENDER_UNAVAILABLE"
    SCHEMATIC_SUPPORT_UNAVAILABLE = "SCHEMATIC_SUPPORT_UNAVAILABLE"
    SCHEMATIC_TIMEOUT = "SCHEMATIC_TIMEOUT"
    SCHEMATIC_TOO_LARGE = "SCHEMATIC_TOO_LARGE"
    SCHEMATIC_WORKER_CRASHED = "SCHEMATIC_WORKER_CRASHED"
    TAG_NOT_FOUND = "TAG_NOT_FOUND"
    UNAUTHORIZED = "UNAUTHORIZED"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    VERIFICATION_ATTEMPTS_EXHAUSTED = "VERIFICATION_ATTEMPTS_EXHAUSTED"
    VERSION_CATALOG_UNAVAILABLE = "VERSION_CATALOG_UNAVAILABLE"
    VERSION_EXISTS = "VERSION_EXISTS"
    VERSION_IN_USE = "VERSION_IN_USE"
    VERSION_NOT_FOUND = "VERSION_NOT_FOUND"
    VOTE_SESSION_NOT_FOUND = "VOTE_SESSION_NOT_FOUND"


class SquidError(Exception):
    """An application failure with separate diagnostic and user-facing details.

    `context` holds diagnostic data; only `public_context` should reach users.
    Messages and end-user actions can contain deferred translations. Diagnostic
    text uses the source language, while `public_detail()` uses the current locale.
    Callers must choose safe public messages; this class does not redact them.
    """

    default_message: ClassVar[str | Text] = tr(
        t"core-errors-an-application-error-occurred = An application error occurred."
    )
    default_title: ClassVar[str | Text] = tr(t"core-errors-application-error = Application error")
    default_code: ClassVar[ErrorCode] = ErrorCode.INTERNAL_ERROR
    default_resource: ClassVar[str | None] = None
    default_developer_action: ClassVar[str | None] = None
    default_end_user_action: ClassVar[str | Text | None] = None

    def __init__(
        self,
        message: str | Text | None = None,
        *,
        code: ErrorCode | None = None,
        resource: str | None = None,
        context: Mapping[str, JSONValue] | None = None,
        public_context: Mapping[str, JSONValue] | None = None,
        developer_action: str | None = None,
        end_user_action: str | Text | None = None,
        title: str | Text | None = None,
    ) -> None:
        self.message = message or self.default_message
        self.title = title or self.default_title
        self.code = code or self.default_code
        self.resource = resource or self.default_resource
        self.context = dict(context or {})
        self.public_context = dict(public_context or {})
        self.developer_action = developer_action or self.default_developer_action
        self.end_user_action = end_user_action or self.default_end_user_action
        super().__init__(self.backend_detail())

    @override
    def __str__(self) -> str:
        return self.backend_detail()

    def _rendered_message(self) -> str:
        if isinstance(self.message, Text):
            return source_text(self.message, format="plain")
        return self.message

    def backend_detail(self) -> str:
        """Return diagnostic (English) text suitable for logs."""
        message = self._rendered_message()
        if not self.developer_action:
            return message
        # A multi-line message is a rendered list of findings, so the action gets its own
        # line rather than being glued to the end of the last item.
        separator = "\n" if "\n" in message else " "
        return f"{message}{separator}{self.developer_action}"

    def public_text(self) -> Text:
        """Return the message and end-user action, translated when the reader's locale is known."""
        return Text.join(" ", (part for part in (self.message, self.end_user_action) if part))

    def public_detail(self) -> str:
        """Render `public_text` in the current locale, for callers that need a string now."""
        return self.public_text().resolve()

    def with_context(
        self,
        *,
        context: Mapping[str, JSONValue] | None = None,
        public_context: Mapping[str, JSONValue] | None = None,
        message: str | Text | None = None,
        developer_action: str | None = None,
        end_user_action: str | Text | None = None,
    ) -> Self:
        """Update this exception in place and return it without replacing its traceback.

        Context mappings are merged, with new values replacing existing keys. Other
        supplied values replace their fields; None leaves a field unchanged. The
        method also refreshes `args` so exception displays use the updated details.
        """
        if context:
            self.context = {**self.context, **context}
        if public_context:
            self.public_context = {**self.public_context, **public_context}
        if message is not None:
            self.message = message
        if developer_action is not None:
            self.developer_action = developer_action
        if end_user_action is not None:
            self.end_user_action = end_user_action
        self.args = (self.backend_detail(),)
        return self


class DomainError(SquidError):
    """Base class for expected domain and user-caused failures."""

    default_message = tr(t"core-operation-failed = The requested operation could not be completed.")
    default_title = tr(t"core-errors-request-failed = Request failed")
    default_code = ErrorCode.DOMAIN_ERROR


class ValidationError(DomainError, ValueError):
    """Input does not satisfy an application rule."""

    def __init__(
        self,
        message: str | Text | None = None,
        *,
        issues: Sequence[ValidationIssue] = (),
        code: ErrorCode | None = None,
        resource: str | None = None,
        context: Mapping[str, JSONValue] | None = None,
        public_context: Mapping[str, JSONValue] | None = None,
        developer_action: str | None = None,
        end_user_action: str | Text | None = None,
        title: str | Text | None = None,
    ) -> None:
        self.field_issues = tuple(issues)
        super().__init__(
            message,
            code=code,
            resource=resource,
            context=context,
            public_context=public_context,
            developer_action=developer_action,
            end_user_action=end_user_action,
            title=title,
        )

    @staticmethod
    def from_schema(error: SchemaError, *, prefix: str = "") -> ValidationError:
        """Retain nested domain issues and safe parameter values from a schema check."""
        issues: list[ValidationIssue] = []
        for entry in error.errors(include_input=False, include_url=False):
            path = "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in entry["loc"])
            ctx = entry.get("ctx", {})
            nested = ctx.get("error")
            if isinstance(nested, ValidationError) and nested.field_issues:
                parent = prefix + (path + "/" if path else "")
                issues.extend(issue.model_copy(update={"field": parent + issue.field}) for issue in nested.field_issues)
            elif path:
                issues.append(decoder_issue(prefix + path, entry["type"], ctx))
        return ValidationError(issues=issues)

    default_message = tr(t"core-supplied-value-invalid = The supplied value is invalid.")
    default_title = tr(t"core-errors-invalid-value = Invalid value")
    default_code = ErrorCode.VALIDATION_ERROR


class NotFoundError(DomainError, LookupError):
    """A requested resource does not exist."""

    default_message = tr(t"core-requested-resource-not-found = The requested resource was not found.")
    default_title = tr(t"core-errors-resource-not-found = Resource not found")
    default_code = ErrorCode.NOT_FOUND


class ConflictError(DomainError, RuntimeError):
    """An operation conflicts with current application state."""

    default_message = tr(t"core-operation-conflict = The operation conflicts with the current state.")
    default_title = tr(t"core-errors-operation-conflict = Operation conflict")


class StaleRevisionError(ConflictError):
    """The caller's revision of a resource is no longer current, so the write was refused.

    Every subclass shares the `REVISION_CONFLICT` code, and the HTTP API answers 412.
    Public context holds the caller's `expected` revision and the stored `current` one,
    each omitted when the raiser does not know it, such as after a lost commit race.
    """

    default_message = tr(t"core-revision-conflict = This item changed elsewhere. Reload it before trying again.")
    default_title = tr(t"core-errors-revision-conflict = Item changed")
    default_code = ErrorCode.REVISION_CONFLICT

    def __init__(
        self,
        expected: int | None = None,
        current: int | None = None,
        *,
        context: Mapping[str, JSONValue] | None = None,
        public_context: Mapping[str, JSONValue] | None = None,
    ) -> None:
        revisions = {name: value for name, value in (("expected", expected), ("current", current)) if value is not None}
        super().__init__(
            context={**revisions, **(context or {})}, public_context={**revisions, **(public_context or {})}
        )


class AuthenticationError(DomainError):
    """Authentication credentials are absent or invalid."""

    default_message = tr(t"core-errors-unauthorized = Unauthorized.")
    default_title = tr(t"core-errors-unauthorized-2 = Unauthorized")
    default_code = ErrorCode.UNAUTHORIZED


class AuthorizationError(DomainError):
    """The authenticated caller is not allowed to perform an operation.

    When a known rule denies access, explain that rule in the public message and
    provide a recovery action when one is known. Keep identities and evaluated
    permission inputs in private context. Use the generic message only when a
    more specific explanation is unavailable or would disclose protected data.
    """

    default_message = tr(
        t"core-errors-you-do-not-have-permission-to-perform = You do not have permission to perform this action."
    )
    default_title = tr(t"core-errors-forbidden = Forbidden")


class AccountRequiredError(AuthorizationError):
    default_message = tr(t"core-account-required-action = A linked account is required for this action.")


class OwnershipRequiredError(AuthorizationError):
    default_message = tr(t"core-owner-required-action = Only the owner can perform this action.")


class GuildContextRequiredError(AuthorizationError):
    default_message = tr(t"core-guild-required-action = This action must be performed in the server it belongs to.")


class RateLimitedError(DomainError):
    """A caller exceeded a rate limit; retry_after is the wait in seconds."""

    default_message = tr(t"core-rate-limited = Too many requests. Please try again later.")
    default_title = tr(t"core-errors-too-many-requests = Too many requests")
    default_code = ErrorCode.RATE_LIMITED

    def __init__(self, retry_after: int) -> None:
        super().__init__(public_context={"retry_after": retry_after})
        self.retry_after = retry_after


class InternalError(SquidError):
    """A failure whose diagnostic detail must not be exposed to callers."""

    default_message = tr(
        t"core-errors-an-internal-application-error-occurred = An internal application error occurred."
    )
    default_title = tr(t"core-errors-internal-error = Internal error")
    default_code = ErrorCode.INTERNAL_ERROR
    default_end_user_action = tr(t"core-retry-later = Please try again later.")


class ConfigurationError(InternalError, ValueError):
    """Application configuration is invalid or incomplete."""

    default_message = tr(t"core-configuration-invalid = Application configuration is invalid.")
    default_code = ErrorCode.CONFIGURATION_ERROR


class InvalidStateError(InternalError, RuntimeError):
    """Internal objects are in an invalid state for the requested operation."""

    default_message = tr(t"core-state-invalid-operation = Application state is invalid for this operation.")
    default_code = ErrorCode.INVALID_STATE


class InfrastructureError(InternalError):
    """An infrastructure dependency failed."""

    default_message = tr(t"core-dependency-failed = An infrastructure dependency failed.")
    default_code = ErrorCode.INFRASTRUCTURE_ERROR


class PersistenceError(InfrastructureError):
    """A persistence operation failed."""

    default_message = tr(t"core-persistence-operation-failed = A persistence operation failed.")
    default_code = ErrorCode.PERSISTENCE_ERROR
    default_resource = "database"


class DataIntegrityError(PersistenceError):
    """Persisted data violates application expectations."""

    default_message = tr(
        t"core-persisted-data-inconsistent = Persisted data is inconsistent with application expectations."
    )
    default_code = ErrorCode.DATA_INTEGRITY_ERROR


class ServiceUnavailableError(InfrastructureError):
    """An external service is temporarily unavailable."""

    default_message = tr(t"core-required-service-temporarily = A required service is temporarily unavailable.")
    default_title = tr(t"core-errors-service-unavailable = Service unavailable")


class DatabaseUnavailableError(ServiceUnavailableError):
    """No database connection could be obtained, because the pool was exhausted or PostgreSQL was unreachable."""

    default_resource = "database"
