"""Failures reported by fixed and automatic composition requests."""

from squid_ui.errors import LayoutError, LayoutSearchExhaustedError, UnsolvableLayoutError
from squid_ui.planning.allocation_policy import SearchDiagnostics
from squid_ui.planning.composition import (
    CandidateViolation,
    CapacityExceeded,
    ConstraintViolation,
    LocalCapacityExceeded,
    UnsupportedCapability,
)


class CompositionRejectedError(LayoutError):
    """The explicit candidate failed; other choices have not been searched."""

    def __init__(self, violations: tuple[CandidateViolation, ...]) -> None:
        self.violations = violations
        super().__init__(f"explicit composition rejected: {violations!r}")


class CompositionInfeasibleError(UnsolvableLayoutError):
    def __init__(self, diagnostics: SearchDiagnostics) -> None:
        self.diagnostics = diagnostics
        limits = tuple(
            dict.fromkeys(
                (violation.limit, violation.used, violation.capacity)
                for violation in diagnostics.violations
                if isinstance(violation, LocalCapacityExceeded)
            )
        )[:8]
        context: dict[str, object] = {}
        if limits:
            context["local_limits"] = [
                {"limit": limit, "used": used, "capacity": capacity} for limit, used, capacity in limits
            ]
        constraints = tuple(
            dict.fromkeys(
                violation.constraint
                for violation in diagnostics.violations
                if isinstance(violation, ConstraintViolation)
            )
        )[:8]
        if diagnostics.unavoidable_overflow:
            context["minimum_costs"] = [
                {"axis": limit.axis, "minimum": limit.used, "capacity": limit.capacity}
                for limit in diagnostics.unavoidable_overflow
            ]
        reasons = (*constraints, *(f"{limit} is {used}, limit {capacity}" for limit, used, capacity in limits))
        super().__init__(
            ": ".join(filter(None, ("no declared composition is feasible", "; ".join(reasons)))),
            context=context or None,
        )


class CompositionUnsupportedError(LayoutError):
    def __init__(self, diagnostics: SearchDiagnostics) -> None:
        self.diagnostics = diagnostics
        features = tuple(
            dict.fromkeys(
                violation.feature
                for violation in diagnostics.violations
                if isinstance(violation, UnsupportedCapability)
            )
        )[:8]
        super().__init__(
            ": ".join(filter(None, ("the target does not support part of this document", "; ".join(features))))
        )


class CompositionSearchExhaustedError(LayoutSearchExhaustedError):
    def __init__(self, diagnostics: SearchDiagnostics) -> None:
        self.diagnostics = diagnostics
        message = "composition search exhausted its allowance before certifying a complete page family"
        # A rejected candidate is evidence about the search, not a proof of infeasibility.
        overflow = next(
            (v for v in diagnostics.violations if isinstance(v, CapacityExceeded | LocalCapacityExceeded)), None
        )
        if overflow is None:
            super().__init__(message)
        else:
            limit = overflow.axis if isinstance(overflow, CapacityExceeded) else overflow.limit
            message += f" (candidate exceeded {limit}, used {overflow.used} of {overflow.capacity})"
            super().__init__(message)
            self.context["candidate_overflow"] = {"limit": limit, "used": overflow.used, "capacity": overflow.capacity}
        self.context.update(
            work_used=diagnostics.work_used,
            work_limit=diagnostics.work_limit,
            generated_states=diagnostics.generated_states,
            target_evaluations=diagnostics.target_evaluations,
            certified_combinations=diagnostics.certified_combinations,
        )
