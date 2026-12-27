"""Show a fallback in place of a subtree that fails to load or render."""

import logging
from collections.abc import Callable
from typing import Any, override

from squid_reactivity import state
from squid_reactivity.resources import Ready
from squid_ui.authoring.semantic import DocumentLike
from squid_ui.interactions import ActionEvent
from squid_ui.runtime.definition import AnyComponent, Component
from squid_ui.runtime.suspense import Suspense
from squid_ui.target_types import RenderTarget

_logger = logging.getLogger(__name__)


class ErrorBoundary[RenderTargetT: RenderTarget = RenderTarget, ContextT = object](Component[RenderTargetT, ContextT]):
    """Show a fallback in place of a child that fails to load or render.

    The boundary catches exceptions raised by ``on_load`` or ``render`` anywhere below
    it, logs them, and renders ``fallback(self)`` until ``retry`` clears ``error``.
    The nearest boundary catches first. Errors raised by a fallback reach the next
    boundary up. Failures in action handlers and services are reported as before.
    """

    error: Exception | None = state(None, opaque=True)

    def __init__(
        self,
        child: Component[RenderTargetT, ContextT],
        fallback: Callable[[ErrorBoundary[RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]],
    ) -> None:
        self.child = child
        self.fallback = fallback

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        if self.error is None:
            return self.child
        return self.fallback(self)

    async def retry(self, event: ActionEvent[Any]) -> None:
        """Place the child again; an ``on_load`` that failed runs again first."""
        self.error = None

    def catch(self, error: Exception) -> None:
        """Log an error from below and switch to the fallback, keeping the first error. Called by the runtime."""
        _logger.error("%s is showing its fallback after an error", type(self).__name__, exc_info=error)
        if self.error is None:
            self.error = error

    @staticmethod
    def enclosing(component: AnyComponent) -> ErrorBoundary[Any, Any] | None:
        """The nearest boundary above a placed component that is still showing its child.

        Returns None below a Suspense that is still loading: its failed load is raised where
        the child would be, which reaches the boundaries above it.
        """
        parent = component._parent
        while parent is not None:
            if isinstance(parent, ErrorBoundary) and parent.error is None:
                return parent
            if isinstance(parent, Suspense) and not isinstance(parent.loaded.status, Ready):
                return None
            parent = parent._parent
        return None
