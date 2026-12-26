"""Installation configuration for the Discord facade."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from squid_reactivity.topics import TopicBus
from squid_ui.content.text import Localization
from squid_ui.ext.discord.contracts import DocumentContent, LocalizationResolver
from squid_ui.ext.discord.delivery import DeliveryResult
from squid_ui.ext.discord.messages.defaults import MessageRootDefaults
from squid_ui.ext.discord.response import ResponseSpec
from squid_ui.profiling import Profiler

if TYPE_CHECKING:
    from squid_ui.ext.discord.request import Request

type ErrorRenderer = Callable[[Request[Any], Exception], DocumentContent]
type ErrorObserver = Callable[[Request[Any], Exception, DeliveryResult | None, str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ErrorPolicy:
    """How commands and component callbacks present and record failures.

    `render` replaces the pending card with a failure document; `observe` runs afterwards
    with the delivery that notice reached, if any, and the source that failed, such as
    `action:save`, `form`, `ui:/builds/{id}` or `command`. Pending commands re-raise the error;
    component dispatch reports it after rolling back the failed action.
    """

    render: ErrorRenderer | None = None
    observe: ErrorObserver | None = None


@dataclass(frozen=True, slots=True)
class Config:
    """Rendering services and response defaults for one client's installed UI runtime."""

    # `default_factory=MessageRootDefaults` leaves both parameters unsolved instead of falling
    # back to their PEP 696 defaults; calling the class applies them.
    defaults: MessageRootDefaults = field(default_factory=lambda: MessageRootDefaults())
    responses: ResponseSpec = field(default_factory=ResponseSpec)
    localization: LocalizationResolver | None = None
    personal_localization: Callable[[Request[Any, Any]], Awaitable[Localization]] | None = None
    """Override the opening locale of private interaction responses after resolving their audience."""
    bus: TopicBus | None = None
    """Optional notifications for external dependencies; reactive objects need no bus."""
    profiler: Profiler | None = None
    errors: ErrorPolicy = field(default_factory=ErrorPolicy)

    def __post_init__(self) -> None:
        if self.defaults.on_error is not None:
            message = "configure application errors with Config.errors, not MessageRootDefaults.on_error"
            raise TypeError(message)


__all__ = ["Config", "ErrorObserver", "ErrorPolicy", "ErrorRenderer"]
