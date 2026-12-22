"""Choose a target representation for authored layout nodes and fit its limits.

plan accepts a Document or layout nodes and returns a PlanResult. Its Scene describes
the chosen display; accompanying bindings connect controls to Python handlers. Planning
does not send the display: a renderer builds the native payload and a frontend delivers it.

A Target combines a dialect, which defines a scene format and its planner, with an
adapter profile describing the renderer library's supported behavior. Limits and
reservations tell the planner how much space that particular display can use.

Shared planning composes authored nodes into candidate representations, allocates
region pages, and searches the legal choices and page cuts. Certification checks
every reachable page combination against target and allocation constraints before
search can retain the resulting layout. Allocation scoring compares certified
families using preferences, fidelity, soft goals, and page turns.
"""

from squid_ui.pages import PagePosition, PagePositionPolicy, resolve_page_position
from squid_ui.planning.allocation_policy import AllocationGoal, RegionPolicy, SearchCompletion, SearchDiagnostics
from squid_ui.planning.caches import ExactPlanCache, PartitionHintCache
from squid_ui.planning.composition import AtomicContract, CertificateScope, OccurrenceId
from squid_ui.planning.errors import (
    CompositionInfeasibleError,
    CompositionRejectedError,
    CompositionSearchExhaustedError,
    CompositionUnsupportedError,
)
from squid_ui.planning.explain import Explanation, explain
from squid_ui.planning.planner import plan
from squid_ui.planning.request import (
    DEFAULT_SEARCH_BUDGET,
    AutomaticComposition,
    CompositionOptions,
    FixedComposition,
)
from squid_ui.planning.resources import ResourceCost, ResourceIdentity
from squid_ui.planning.result import (
    PlanEvent,
    PlanMetrics,
    PlanReport,
    PlanResult,
    PlanReuse,
    PlanSeverity,
)
from squid_ui.planning.spread import MessageSpread, plan_spread
from squid_ui.planning.target import AdapterProfile, PlanningTarget, PreparedExtension, Target, TargetDialect
from squid_ui.target_types import Renderable, RenderTarget

__all__ = [
    "DEFAULT_SEARCH_BUDGET",
    "AdapterProfile",
    "AllocationGoal",
    "AtomicContract",
    "AutomaticComposition",
    "CertificateScope",
    "CompositionInfeasibleError",
    "CompositionOptions",
    "CompositionRejectedError",
    "CompositionSearchExhaustedError",
    "CompositionUnsupportedError",
    "ExactPlanCache",
    "Explanation",
    "FixedComposition",
    "MessageSpread",
    "OccurrenceId",
    "PagePosition",
    "PagePositionPolicy",
    "PartitionHintCache",
    "PlanEvent",
    "PlanMetrics",
    "PlanReport",
    "PlanResult",
    "PlanReuse",
    "PlanSeverity",
    "PlanningTarget",
    "PreparedExtension",
    "RegionPolicy",
    "RenderTarget",
    "Renderable",
    "ResourceCost",
    "ResourceIdentity",
    "SearchCompletion",
    "SearchDiagnostics",
    "Target",
    "TargetDialect",
    "explain",
    "plan",
    "plan_spread",
    "resolve_page_position",
]
