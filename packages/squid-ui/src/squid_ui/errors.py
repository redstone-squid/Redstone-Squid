"""Typed failures raised at the logical, planning, and drawing boundaries."""

from types import TracebackType


class SquidUiError(Exception):
    """Base for UI-specific failures across layout, forms, history, and adapters.

    Some subclasses also inherit standard exception types. Argument validation and
    application callbacks may raise exceptions outside this hierarchy.
    """


class LayoutError(SquidUiError):
    """Base class for frontend-neutral layout failures."""


class LayoutInvariantError(LayoutError):
    """The logical document is malformed or has ambiguous identity."""


class LayoutDegradedError(LayoutError):
    """Strict planning rejected a declared degradation."""


class UnsolvableLayoutError(LayoutError):
    """No declared representation satisfies the selected target.

    Context contains layout metadata only, never rendered text or submitted values.
    """

    def __init__(self, message: str, *, context: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.context: dict[str, object] = dict(context or {})


class LayoutSearchExhaustedError(LayoutError):
    """The bounded search ended without establishing a feasible layout."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.context: dict[str, object] = {"reason": "search_budget_exhausted"}


class DrawInvariantError(LayoutError):
    """A renderer produced output that violates its target contract."""


class ExistingLayoutError(LayoutError):
    """A host-owned view is already invalid before Squid contributes anything to it."""

    def __init__(self, violations: list[str]) -> None:
        super().__init__("; ".join(violations))
        self.violations = violations


class LimitViolationError(LayoutError):
    """A built display exceeds a target limit and the caller forbade clamping."""

    def __init__(self, interventions: list[str]) -> None:
        super().__init__("; ".join(interventions))
        self.interventions = interventions


class FailureCollector:
    """Keep running independent steps past their failures, then raise them together.

    Each ``with failures:`` block records an ``Exception`` and continues after it.
    Cancellation and other ``BaseException`` types still propagate.

        failures = FailureCollector("shutdown failed")
        with failures:
            close_view()
        with failures:
            await wait_services()
        failures.raise_group()
    """

    def __init__(self, message: str) -> None:
        self.message = message
        self.errors: list[Exception] = []

    def __enter__(self) -> None:
        pass

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, traceback: TracebackType | None
    ) -> bool:
        if isinstance(error, Exception):
            self.errors.append(error)
            return True
        return False

    def take(self) -> ExceptionGroup[Exception] | None:
        """Group and clear the recorded failures, or return None when there are none."""
        if not self.errors:
            return None
        errors, self.errors = self.errors, []
        return ExceptionGroup(self.message, errors)

    def raise_group(self) -> None:
        """Raise and clear the recorded failures as one group, if there are any."""
        if (group := self.take()) is not None:
            raise group


__all__ = [
    "DrawInvariantError",
    "ExistingLayoutError",
    "FailureCollector",
    "LayoutDegradedError",
    "LayoutError",
    "LayoutInvariantError",
    "LayoutSearchExhaustedError",
    "LimitViolationError",
    "SquidUiError",
    "UnsolvableLayoutError",
]
