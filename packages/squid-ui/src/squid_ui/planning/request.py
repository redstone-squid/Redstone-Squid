"""One plan's inputs and exact replay identity."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, TypedDict, override

from squid_ui import scene
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.pages import PagePosition
from squid_ui.palette import DEFAULT_PALETTE, Palette
from squid_ui.paths import ComponentPath
from squid_ui.planning.allocation_policy import RegionPolicy
from squid_ui.planning.composition import CertificateScope, OccurrenceId, TargetRules
from squid_ui.planning.identity import FingerprintCache
from squid_ui.planning.pagination.navigation import NavFactory
from squid_ui.planning.resources import EMPTY_COST, ResourceCost
from squid_ui.planning.target import PlanningTarget
from squid_ui.presentation_state import PresentationState

if TYPE_CHECKING:
    from squid_ui._placements import PlacementScope
    from squid_ui.planning.caches import PreparedFragmentCache

DEFAULT_SEARCH_BUDGET = 512


@dataclass(frozen=True, slots=True)
class CompositionOptions:
    """Explicit choices keyed by occurrence path; a sole offer is selected automatically.

    Set automatic=True for composition search. Fixed selections and partitions then
    constrain its domain. Page coordinates only select certified output.
    Work_limit bounds both fixed evaluation and automatic search through scene assembly.
    """

    selections: Mapping[OccurrenceId, str] = field(default_factory=dict)
    automatic: bool = False
    policies: Mapping[OccurrenceId, RegionPolicy] = field(default_factory=dict)
    partitions: Mapping[OccurrenceId, tuple[int, ...]] = field(default_factory=dict)
    pages: Mapping[OccurrenceId, int] = field(default_factory=dict)
    work_limit: int = 50_000
    excluded: tuple[tuple[tuple[OccurrenceId, str], ...], ...] = field(default=(), repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "selections", MappingProxyType(dict(self.selections)))
        for name in ("policies", "partitions", "pages"):
            object.__setattr__(self, name, MappingProxyType(dict(getattr(self, name))))
        if type(self.work_limit) is not int or self.work_limit < 1:
            message = "composition work limit must be a positive integer"
            raise ValueError(message)
        if not self.automatic and (self.policies or self.partitions or self.pages):
            message = "page and allocation options require automatic composition"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class FixedComposition[RenderTargetT, BodyT: scene.Body]:
    """Build explicit choices with custom rules, under the same checks as built-in composition.

    Rules must measure the selected tree, prepare immutable output, and validate
    construction independently. Reservations and platform capacities remain mandatory.
    The authored input reaches the rules as written: target input preparation belongs
    to a dialect's own rules.
    """

    rules: TargetRules[RenderTargetT, Any, Any, BodyT, Any]
    selections: Mapping[OccurrenceId, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "selections", MappingProxyType(dict(self.selections)))


@dataclass(frozen=True, slots=True)
class AutomaticComposition[RenderTargetT, BodyT: scene.Body]:
    """Search custom rules with the built-in allocation search and page selection."""

    rules: TargetRules[RenderTargetT, Any, Any, BodyT, Any]
    options: CompositionOptions = CompositionOptions(automatic=True)

    def __post_init__(self) -> None:
        if not self.options.automatic:
            message = "AutomaticComposition requires automatic options"
            raise ValueError(message)


type Composition[RenderTargetT, BodyT: scene.Body] = (
    CompositionOptions | FixedComposition[RenderTargetT, BodyT] | AutomaticComposition[RenderTargetT, BodyT]
)
"""Explicit composition: options for the target's own rules, or custom rules with their options."""


class Identity:
    """Keep an exact plan cache key's value alive and compare it by identity."""

    __slots__ = ("value",)

    def __init__(self, value: object) -> None:
        self.value = value

    @override
    def __eq__(self, other: object) -> bool:
        return isinstance(other, Identity) and self.value is other.value


class StaticPlanOptions(TypedDict, total=False):
    """The planner inputs a sessionless render accepts.

    Split from :class:`PlanOptions` so that an entry point which plans no session cannot be
    handed one: `render_static` takes this, and rejecting `session` there is the point of it.
    """

    chrome: Chrome
    localization: Localization
    palette: Palette
    strict: bool
    nav: NavFactory | None
    reservation: ResourceCost
    inspect_layout: bool
    composition: CompositionOptions | None


class PlanOptions(StaticPlanOptions, total=False):
    """Every planner input except the target, which each entry point defaults differently.

    Spelled as a TypedDict so that a function forwarding planner inputs declares them once
    rather than restating ten parameters and ten forwardings. :class:`PlanRequest` remains the
    value the planner sees; this is only how a caller's keywords reach it.
    """

    positions: Mapping[str, PagePosition] | None
    session: PresentationState | None
    search_budget: int | None


@dataclass(frozen=True, slots=True)
class PlanRequest[BodyT: scene.Body, RenderTargetT, AdapterT]:
    """Carry the target, display preferences, and presentation state through one plan.

    These are the caller's inputs. A backend can reduce the target's limits for a
    reservation or resolve framework labels into the requested language without
    replacing values in this request.

    exact_key identifies the original objects for replaying one owner's live result.
    Caches are supplied separately because their contents outlive this call.
    """

    target: PlanningTarget[Any, BodyT, RenderTargetT, AdapterT]
    chrome: Chrome = default_chrome
    localization: Localization = NEUTRAL
    palette: Palette = DEFAULT_PALETTE
    strict: bool = False
    preserve_content: bool = False
    """Reject omissions and shortenings, unlike `strict`, which rejects every fidelity effect."""
    reservation: ResourceCost = EMPTY_COST
    positions: Mapping[str, PagePosition] | None = None
    nav: NavFactory | None = None
    session: PresentationState | None = None
    composition: Composition[RenderTargetT, BodyT] | None = None
    mount: bool | None = None
    """Whether to plan a mounted view; None means mounted exactly when `composition` is None."""
    search_budget: int | None = None
    inspect_layout: bool = False
    certificate_scope: CertificateScope = CertificateScope.FAMILY
    fingerprints: FingerprintCache | None = field(default=None, compare=False, repr=False)
    prepared_fragments: PreparedFragmentCache | None = field(default=None, compare=False, repr=False, kw_only=True)

    presentation: PresentationState = field(init=False, compare=False, repr=False)
    """`session`, or the empty state standing in for it -- resolved once, so that a request
    without a session still has one stable presentation identity for exact replay."""
    scopes: Mapping[ComponentPath, PlacementScope] = field(init=False, compare=False, repr=False)
    mounted: bool = field(init=False, compare=False, repr=False)
    """`mount` resolved. A mounted view gets the dialect's default navigation, always publishes
    session updates, and adapts its forms to fit; a one-off composition does none of these."""

    def __post_init__(self) -> None:
        if self.search_budget is not None and (type(self.search_budget) is not int or self.search_budget < 1):
            message = "planner search budget must be a positive integer"
            raise ValueError(message)
        object.__setattr__(self, "presentation", self.session if self.session is not None else PresentationState())
        object.__setattr__(self, "scopes", self.presentation.placements.selected)
        object.__setattr__(self, "mounted", self.composition is None if self.mount is None else self.mount)

    @property
    def navigation(self) -> NavFactory | None:
        """The requested navigation, or a mounted view's dialect default."""
        if self.nav is None and self.mounted:
            return self.target.dialect.navigation
        return self.nav

    @property
    def custom_rules(self) -> TargetRules[RenderTargetT, Any, Any, BodyT, Any] | None:
        """Rules supplied in place of the target's own, if any."""
        if isinstance(self.composition, FixedComposition | AutomaticComposition):
            return self.composition.rules
        return None

    def allocation_key(self) -> tuple[object, ...]:
        """Capture the environment shared by exact replay and allocation reuse."""
        return (
            Identity(self.scopes),
            Identity(self.target),
            Identity(self.chrome),
            Identity(self.localization),
            Identity(self.palette),
            self.reservation,
            self.strict,
            self.preserve_content,
            Identity(self.nav),
            getattr(self.nav, "version", 0),
            self.mounted,
            Identity(self.custom_rules),
            self.search_budget,
            self.inspect_layout,
            self.certificate_scope,
        )

    def exact_key(self) -> tuple[object, ...]:
        """Include binding-bearing configuration and a copy of transient positions.

        Source identity and presentation revision are checked by ExactPlanCache.
        Navigation factories can expose a changing integer version.
        """
        return (
            *self.allocation_key(),
            Identity(self.composition),
            None if self.positions is None else tuple(sorted(self.positions.items())),
        )


__all__ = [
    "AutomaticComposition",
    "Composition",
    "FixedComposition",
    "Identity",
    "PlanOptions",
    "PlanRequest",
    "StaticPlanOptions",
]
