"""Failures reported by fixed and automatic composition requests."""

from squid_ui.errors import LayoutError, LayoutSearchExhaustedError, UnsolvableLayoutError
from squid_ui.planning.allocation_policy import SearchDiagnostics
from squid_ui.planning.composition import CandidateViolation, LocalCapacityExceeded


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
        if diagnostics.unavoidable_overflow:
            context["minimum_costs"] = [
                {"axis": limit.axis, "minimum": limit.used, "capacity": limit.capacity}
                for limit in diagnostics.unavoidable_overflow
            ]
        super().__init__(
            "no declared composition is feasible",
            context=context or None,
        )


class CompositionUnsupportedError(LayoutError):
    def __init__(self, diagnostics: SearchDiagnostics) -> None:
        self.diagnostics = diagnostics
        super().__init__("composition search requires unsupported vocabulary or resource axes")


class CompositionSearchExhaustedError(LayoutSearchExhaustedError):
    def __init__(self, diagnostics: SearchDiagnostics) -> None:
        self.diagnostics = diagnostics
        super().__init__("composition search exhausted its allowance before certifying a complete page family")
        self.context.update(
            work_used=diagnostics.work_used,
            work_limit=diagnostics.work_limit,
            generated_states=diagnostics.generated_states,
            target_evaluations=diagnostics.target_evaluations,
            certified_combinations=diagnostics.certified_combinations,
        )
