"""Typed candidate composition shared by target realization rules.

This boundary evaluates an explicitly selected composition. Choosing offers and
certifying all reachable page combinations belongs to composition search.
"""

from collections.abc import Callable, Generator, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import StrEnum
from itertools import pairwise
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Generic, Protocol, TypeVar, runtime_checkable

from squid_ui.authoring.adaptations import Budgeted
from squid_ui.authoring.presentations import AtomicNode, FidelityEffect, Omission, SemanticRef, Shortening
from squid_ui.authoring.semantic import ComponentPlacement, Contextual, Document
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.assets import Asset
from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.errors import DrawInvariantError, LayoutInvariantError, LayoutSearchExhaustedError
from squid_ui.interactions import ActionBinding
from squid_ui.interactions.forms import FormBinding
from squid_ui.pages import FIRST_PAGE, PageOwnership, PagePosition
from squid_ui.palette import DEFAULT_PALETTE, Palette
from squid_ui.paths import ROOT, ComponentPath, Path
from squid_ui.planning.pagination.navigation import NavFactory
from squid_ui.planning.resources import EMPTY_COST, ResourceCost, TargetLimits
from squid_ui.planning.resources import ResourceIdentity as ResourceIdentity
from squid_ui.planning.semantic_correspondence import SourceScope, budget_floor
from squid_ui.planning.semantic_index import Placement as Placement
from squid_ui.planning.semantic_index import SemanticGraph, SemanticUnit, SemanticValue
from squid_ui.presentation_state import PresentationState
from squid_ui.target_types import Axis

if TYPE_CHECKING:
    from squid_ui.layout import LayoutContext
    from squid_ui.planning.caches import PreparedFragmentCache
    from squid_ui.planning.target import ExtensionAdapter


@dataclass(frozen=True, slots=True)
class OccurrenceId:
    """One placement, distinct from semantic identity and representation choice."""

    path: Path


class CertificateScope(StrEnum):
    """Which combinations of region pages have to fit.

    `ONWARD` checks the selected view and those after it. The pages before it keep the ends
    they were delivered with.
    """

    VIEW = "view"
    ONWARD = "onward"
    FAMILY = "family"


@dataclass(frozen=True, slots=True)
class FragmentCoverage:
    logical: OccurrenceId
    start: int
    end: int
    sources: frozenset[SemanticRef]
    repeated: frozenset[SemanticRef] = frozenset()
    page: bool = False
    """Whether this fragment is a page of its region, not a piece of one."""


@dataclass(frozen=True, slots=True)
class BoundFragment[PayloadT]:
    """A fitted control whose handler depends on the exact fragment displayed."""

    payload: PayloadT
    binding: ActionBinding | None
    """A read-only fragment clears the binding of the complete control."""


@dataclass(frozen=True, slots=True)
class FragmentContract[PayloadT]:
    """Ordered source units and a pure constructor for an exact contiguous fragment.

    The target declares legal ends, including the final end. Repeated sources are
    continuation chrome (for example table headings), never ordinary content.
    """

    units: tuple[frozenset[SemanticRef], ...]
    legal_ends: tuple[int, ...]
    payload: Callable[[int, int], PayloadT | BoundFragment[PayloadT]]
    repeated: frozenset[SemanticRef] = frozenset()
    continuations: bool = False
    anchors: tuple[SemanticRef, ...] = ()
    """Individual targets when several units share the same semantic source."""

    def __post_init__(self) -> None:
        if (
            not self.units
            or (self.anchors and len(self.anchors) != len(self.units))
            or any(left >= right for left, right in pairwise(self.legal_ends))
            or (not self.legal_ends or self.legal_ends[0] < 1 or self.legal_ends[-1] != len(self.units))
        ):
            message = "fragment contract needs ordered legal ends covering every unit"
            raise LayoutInvariantError(message)
        seen: set[SemanticRef] = set()
        for unit in self.units:
            if not unit or (not self.continuations and seen.intersection(unit)) or self.repeated.intersection(unit):
                message = "ordinary fragment sources must be nonempty, disjoint, and separate from continuation sources"
                raise LayoutInvariantError(message)
            seen.update(unit)


@dataclass(frozen=True, slots=True)
class ContextualChrome[RenderTargetT, PayloadT]:
    content: Contextual[RenderTargetT, Any]
    realize: Callable[
        [Document[RenderTargetT, Any], PlanningContext],
        tuple[CandidateComposition[RenderTargetT, PayloadT], ...],
    ]
    counts_only: bool = False
    """The output depends on the page number and page count, never on what a page holds."""


@dataclass(frozen=True, slots=True)
class PageWeights:
    """Cumulative costs for contiguous cuts plus a fixed adjustment per page.

    A list can charge each row for its separator and subtract one separator
    per page. Even a single unit must cost at least zero after adjustment.
    """

    axis: Axis
    prefix: tuple[int, ...]
    overhead: int = 0

    def __post_init__(self) -> None:
        if (
            not self.prefix
            or self.prefix[0] != 0
            or any(right - left < max(0, -self.overhead) for left, right in pairwise(self.prefix))
        ):
            message = "page weights require nonnegative costs and a prefix starting at zero"
            raise LayoutInvariantError(message)


@dataclass(frozen=True, slots=True)
class RegionContract[RenderTargetT, PayloadT]:
    """Target-declared pagination chrome, composed and charged on every visible page."""

    key: str
    chrome: ContextualChrome[RenderTargetT, PayloadT]
    chars: int | None = None
    min_fill: int = 0
    widows: int = 1
    owner: PageOwnership = FIRST_PAGE
    cursor_key: str | None = None
    per: int | None = None
    """Most items per page. Items that must stay together can pass it, and a long one can continue on more pages."""
    required_ends: tuple[int, ...] = ()
    max_units: int | None = None
    """Hard maximum source units per page, independent of page contents and chrome."""
    weights: PageWeights | None = None

    def __post_init__(self) -> None:
        if self.max_units is not None and self.max_units < 1:
            message = "region page unit limit must be positive"
            raise LayoutInvariantError(message)


@dataclass(frozen=True, slots=True)
class SemanticOccurrence[RenderTargetT]:
    identity: OccurrenceId
    graph: SemanticGraph[RenderTargetT, Any]
    reference: SemanticRef
    placement: Placement = Placement.CONTENT
    origin: SourceScope[RenderTargetT, Any] | None = None
    fragment: FragmentCoverage | None = None
    palette: Palette | None = None
    """Inherited palette for this presentation, including across alternative graphs."""
    enclosing: SemanticOccurrence[RenderTargetT] | None = None
    """The original scope surrounding an alternative's separate presentation graph."""

    def __post_init__(self) -> None:
        if self.reference not in self.graph.units:
            message = "an occurrence needs a resolved reference in its semantic graph"
            raise LayoutInvariantError(message)

    @property
    def unit(self) -> SemanticUnit[RenderTargetT, Any]:
        return self.graph.units[self.reference]

    @property
    def parent(self) -> SemanticUnit[RenderTargetT, Any]:
        """The unit directly around this one, which must have one."""
        parent = self.unit.parent
        assert parent is not None, "the root has no parent"
        return self.graph.units[parent]

    def ancestors(self) -> Iterator[SemanticValue[RenderTargetT, Any]]:
        occurrence: SemanticOccurrence[RenderTargetT] | None = self
        while occurrence is not None:
            parent = occurrence.graph.units[occurrence.reference].parent
            while parent is not None:
                unit = occurrence.graph.units[parent]
                yield unit.value
                parent = unit.parent
            occurrence = occurrence.enclosing

    @property
    def sources(self) -> frozenset[SemanticRef]:
        if self.fragment is not None:
            return self.fragment.sources | self.fragment.repeated
        return self.origin.references(self.reference) if self.origin is not None else self.graph.atoms(self.reference)

    @property
    def page_source(self) -> SemanticRef:
        return self.origin.page_boundary(self.reference) if self.origin is not None else self.reference

    def scope_effects(self, effects: tuple[FidelityEffect, ...]) -> tuple[FidelityEffect, ...]:
        """Resolve an extension's local effect references into the shared source graph."""
        scoped: list[FidelityEffect] = []
        for effect in effects:
            reference = (
                self.reference if effect.source.keys == self.reference.keys[-1:] else self.graph.resolve(effect.source)
            )
            sources = self.origin.references(reference) if self.origin is not None else frozenset({reference})
            scoped.extend(replace(effect, source=source) for source in sorted(sources, key=SemanticRef.order))
        return tuple(scoped)


@dataclass(frozen=True, slots=True)
class AtomicContract:
    """Declared costs and legal placements for one opaque realization.

    Shared costs identify reusable resources; their live values come from evaluation.
    The complete target must still validate the prepared native output independently.
    """

    cost: ResourceCost = EMPTY_COST
    shared_costs: Mapping[ResourceIdentity, ResourceCost] = field(default_factory=dict)
    capabilities: frozenset[str] = frozenset()
    placements: frozenset[Placement] = frozenset(Placement)

    def __post_init__(self) -> None:
        object.__setattr__(self, "shared_costs", MappingProxyType(dict(self.shared_costs)))

    @property
    def total(self) -> ResourceCost:
        result = self.cost
        for cost in self.shared_costs.values():
            result += cost
        return result


@dataclass(frozen=True, slots=True)
class RealizationOffer[RenderTargetT, PayloadT]:
    """A target's declared representation, with its source structure still available.

    Payloads describe the selected representation; they cannot authorize hidden
    fitting. Children identify the occurrences this representation needs composed.
    The target must expose further structure before the core can split an atom.
    """

    occurrence: SemanticOccurrence[RenderTargetT]
    key: str
    payload: PayloadT
    children: tuple[SemanticOccurrence[RenderTargetT], ...] = ()
    effects: tuple[FidelityEffect, ...] = ()
    preference: int = 0
    interaction: bool = False
    binding: ActionBinding | None = None
    form: FormBinding[Any] | None = None
    atomic: AtomicContract | None = None
    flow: bool = False
    """Allow contiguous fragments of the declared children, preserving this shell."""
    keep_with_next: bool = False
    fragments: FragmentContract[PayloadT] | None = None
    region: RegionContract[RenderTargetT, PayloadT] | None = None
    preference_priority: int | None = None
    """Compare this subtree as a sibling preference scope, even without a pager."""
    forms: tuple[tuple[SemanticRef, int | str], ...] = ()
    """Elements this shows in a version other than their first, as `PlannedElement.form` reports it."""
    rejections: tuple[CandidateViolation, ...] = ()
    """Intrinsic failures that rule out this offer for every partition."""

    minimum_cost: ResourceCost | None = field(default=None, kw_only=True)
    """Unavoidable additive cost of this realization, excluding its children.

    None leaves the subtree opaque to lower-bound analysis. Non-opaque offers
    guarantee their children are realized, subject to pagination.
    """

    minimum_subtree_cost: ResourceCost = field(default=EMPTY_COST, kw_only=True)
    """A lower bound for the realization and its children together."""

    def atomic_violations(self, context: PlanningContext) -> tuple[CandidateViolation, ...]:
        """Check an opaque offer using its declared placement, capabilities, and costs."""
        occurrence = self.occurrence
        semantic = occurrence.graph.units[occurrence.reference].value
        contract = self.atomic
        if contract is None and not isinstance(semantic, AtomicNode):
            return ()
        if contract is None or self.children:
            message = "opaque atomic offers require a contract and cannot expose invented children"
            raise LayoutInvariantError(message)
        if isinstance(semantic, AtomicNode) and self.effects != occurrence.scope_effects(semantic.effects):
            message = "atomic offers must retain the author's declared effects"
            raise LayoutInvariantError(message)
        failures: list[CandidateViolation] = []
        if missing := contract.capabilities - context.capabilities:
            failures.append(
                UnsupportedCapability(occurrence.identity, "atomic requirements: " + ", ".join(sorted(missing)))
            )
        if occurrence.placement not in contract.placements:
            failures.append(ConstraintViolation(occurrence.identity, "atomic placement"))
        failures.extend(
            CapacityExceeded(occurrence.identity, axis, used, capacity)
            for axis, used, capacity in contract.total.over(context.capacities)
        )
        return tuple(failures)


class DiscoveryCompletion(StrEnum):
    COMPLETE = "complete"
    UNSUPPORTED = "unsupported"
    EXHAUSTED = "exhausted"


@dataclass(frozen=True, slots=True)
class OfferDiscovery[RenderTargetT, PayloadT]:
    """The offers rules found for one occurrence, and whether that search was complete.

    A complete empty domain is infeasible; interrupted discovery must never look like one.
    """

    offers: tuple[RealizationOffer[RenderTargetT, PayloadT], ...]
    completion: DiscoveryCompletion = DiscoveryCompletion.COMPLETE
    limitation: str | None = None

    fixed_descendants: tuple[RealizationOffer[RenderTargetT, PayloadT], ...] = ()
    """Complete, single-offer child domains prepared with this occurrence, in preorder."""

    @classmethod
    def of(
        cls,
        offers: tuple[RealizationOffer[RenderTargetT, PayloadT], ...] | OfferDiscovery[RenderTargetT, PayloadT],
    ) -> OfferDiscovery[RenderTargetT, PayloadT]:
        """Wrap a plain offer tuple: nonempty is complete, empty is unsupported vocabulary."""
        if isinstance(offers, OfferDiscovery):
            return offers
        return cls(offers, DiscoveryCompletion.COMPLETE if offers else DiscoveryCompletion.UNSUPPORTED)


@dataclass(frozen=True, slots=True)
class CandidateComposition[RenderTargetT, PayloadT]:
    offer: RealizationOffer[RenderTargetT, PayloadT]
    children: tuple[CandidateComposition[RenderTargetT, PayloadT], ...] = ()
    has_regions: bool = field(init=False, repr=False, compare=False)
    """Whether this part is or contains a region whose page is still to be chosen."""
    has_pages: bool = field(init=False, repr=False, compare=False)
    """Whether this part is or contains a chosen page, which may need navigation."""

    def __post_init__(self) -> None:
        coverage = self.offer.occurrence.fragment
        regions = self.offer.region is not None or any(child.has_regions for child in self.children)
        pages = (coverage is not None and coverage.page) or any(child.has_pages for child in self.children)
        object.__setattr__(self, "has_regions", regions)
        object.__setattr__(self, "has_pages", pages)
        expected = tuple(child.identity for child in self.offer.children)
        actual = tuple(child.offer.occurrence.identity for child in self.children)
        if actual != expected:
            message = "candidate children must realize the offer's declared occurrences in order"
            raise LayoutInvariantError(message)
        if any(
            child.offer.occurrence.graph is not expected_child.graph
            or child.offer.occurrence.reference != expected_child.reference
            or child.offer.occurrence.placement != expected_child.placement
            or child.offer.occurrence.origin is not expected_child.origin
            or child.offer.occurrence.fragment != expected_child.fragment
            or child.offer.occurrence.enclosing is not expected_child.enclosing
            for child, expected_child in zip(self.children, self.offer.children, strict=True)
        ):
            message = "candidate children must retain their declared semantic source and placement"
            raise LayoutInvariantError(message)
        if len(set(actual)) != len(actual):
            message = "repeated content needs separate occurrence identities"
            raise LayoutInvariantError(message)


class WorkBudget:
    """One shared allowance for offers, evaluation, construction, and validation."""

    __slots__ = ("_evaluations", "_limit", "_spent")

    def __init__(self, limit: int) -> None:
        if type(limit) is not int or limit < 0:
            message = "planning work limit must be a non-negative integer"
            raise LayoutInvariantError(message)
        self._limit = limit
        self._spent = 0
        self._evaluations = 0

    @property
    def spent(self) -> int:
        return self._spent

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def target_evaluations(self) -> int:
        return self._evaluations

    @property
    def remaining(self) -> int:
        return self._limit - self._spent

    @contextmanager
    def allowance(self, limit: int) -> Generator[None]:
        """Bound one phase without spending the allowance reserved for later phases."""
        if type(limit) is not int or limit < 0:
            message = "phase work limit must be a non-negative integer"
            raise LayoutInvariantError(message)
        previous = self._limit
        self._limit = min(previous, self._spent + limit)
        try:
            yield
        finally:
            self._limit = previous

    def consume(self, amount: int = 1) -> None:
        if type(amount) is not int or amount < 0:
            message = "planning work must be a non-negative integer"
            raise LayoutInvariantError(message)
        if self._spent + amount > self._limit:
            message = "shared composition work budget exhausted"
            raise LayoutSearchExhaustedError(message)
        self._spent += amount


@dataclass(frozen=True, slots=True)
class PlanningContext:
    work: WorkBudget
    localization: Localization = NEUTRAL
    strict: bool = True
    palette: Palette = DEFAULT_PALETTE
    capabilities: frozenset[str] = frozenset()
    capacities: Mapping[Axis, int] = field(default_factory=dict)
    chrome: Chrome = default_chrome
    navigation: NavFactory | None = None
    mounted: bool = False
    assets: tuple[Asset, ...] = ()
    escape_text: Callable[[str], str] | None = None
    presentation: PresentationState = field(default_factory=PresentationState)
    extensions: Mapping[str, ExtensionAdapter[Any, Any]] = field(default_factory=dict)
    limits: TargetLimits | None = None
    inspect_layout: bool = False
    certificate_scope: CertificateScope = CertificateScope.FAMILY
    page_overrides: Mapping[OccurrenceId, int] = field(default_factory=dict)
    positions: Mapping[str, PagePosition] = field(default_factory=dict)
    delivered_cuts: Mapping[str, tuple[int, ...]] = field(default_factory=dict)
    """Page ends on the delivered display by cursor key, so that a turned page starts where the last one ended.

    A family certificate does not need them, because its cuts hold on every page.
    """
    preserve_content: bool = False
    """Reject omissions and shortenings while still allowing other fidelity effects."""

    pager: str | None = field(default=None, kw_only=True)
    """The ID of the region whose page buttons are being made."""

    measure_scopes: bool = field(default=True, kw_only=True)
    """Collect per-occurrence costs in addition to the complete message cost."""

    prepared_fragments: PreparedFragmentCache | None = field(default=None, compare=False, repr=False, kw_only=True)
    drawn_text: dict[int, tuple[object, str]] = field(default_factory=dict, compare=False, repr=False, kw_only=True)
    """Text a target has already drawn for a payload, by the payload's `id`. Holding the payload keeps its `id` unique."""

    def forbids(self, effects: Iterable[FidelityEffect]) -> bool:
        """Whether a realization with these fidelity effects is out of bounds for this plan."""
        if self.strict:
            return any(True for _ in effects)
        return self.preserve_content and any(isinstance(effect, Omission | Shortening) for effect in effects)

    def changed_forms(self, offers: Iterable[RealizationOffer[Any, Any]]) -> int:
        """Count the offers that would change the form of content already on the delivered display."""
        forms = self.presentation.forms
        return sum(forms.get(offer.occurrence.identity, offer.key) != offer.key for offer in offers) if forms else 0


ResourceT_co = TypeVar("ResourceT_co", covariant=True)


@dataclass(frozen=True, slots=True)
class SharedUse(Generic[ResourceT_co]):  # noqa: UP046 - immutable declarations are covariant across targets.
    identity: ResourceIdentity
    value: ResourceT_co
    cost: ResourceCost

    @staticmethod
    def attachment(asset: Asset, cost: ResourceCost = EMPTY_COST) -> SharedUse[Asset]:
        """Declare a delivery asset and the capacity it consumes on this target."""
        return SharedUse(ResourceIdentity("attachment", asset.key), asset, cost)


class SharedResourceConflictError(LayoutInvariantError):
    """Two declarations cannot coexist in one visible resource scope."""

    def __init__(self, identity: ResourceIdentity) -> None:
        self.identity = identity
        super().__init__(f"conflicting declarations for shared resource {identity}")


@dataclass(frozen=True, slots=True)
class SharedResources[ResourceT]:
    uses: Mapping[ResourceIdentity, SharedUse[ResourceT]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "uses", MappingProxyType(dict(self.uses)))

    @property
    def cost(self) -> ResourceCost:
        result = EMPTY_COST
        for use in self.uses.values():
            result += use.cost
        return result

    @classmethod
    def combine(cls, uses: Iterable[SharedUse[ResourceT]]) -> SharedResources[ResourceT]:
        combined: dict[ResourceIdentity, SharedUse[ResourceT]] = {}
        for use in uses:
            previous = combined.get(use.identity)
            if previous is not None and (previous.value != use.value or previous.cost != use.cost):
                raise SharedResourceConflictError(use.identity)
            combined.setdefault(use.identity, use)
        return cls(combined)


@dataclass(frozen=True, slots=True)
class CapacityExceeded:
    occurrence: OccurrenceId
    axis: Axis
    used: int
    capacity: int


@dataclass(frozen=True, slots=True)
class UnsupportedCapability:
    occurrence: OccurrenceId
    feature: str


@dataclass(frozen=True, slots=True)
class ConstraintViolation:
    occurrence: OccurrenceId
    constraint: str


@dataclass(frozen=True, slots=True)
class LocalCapacityExceeded:
    occurrence: OccurrenceId
    limit: str
    used: int
    capacity: int


type CandidateViolation = CapacityExceeded | UnsupportedCapability | ConstraintViolation | LocalCapacityExceeded


@dataclass(frozen=True, slots=True)
class Evaluation[ResourceT, PreparationT = None]:
    """Facts about one composition, never a proof that every layout is infeasible.

    Additive cost excludes identified shared resources. Their costs are charged
    once after composing the complete visible tree, including repeated chrome.
    """

    additive_cost: ResourceCost = EMPTY_COST
    resources: SharedResources[ResourceT] = field(default_factory=lambda: SharedResources[ResourceT]())
    violations: tuple[CandidateViolation, ...] = ()
    effects: tuple[FidelityEffect, ...] = ()
    interactions: frozenset[SemanticRef] = frozenset()
    preparation: PreparationT | None = None
    """Immutable target preparation; required for a feasible, selected candidate."""
    text: tuple[str, ...] = ()
    """Expected visible text in target traversal order, for independent construction checks."""

    resource_axes: frozenset[Axis] = frozenset()
    """Axes the target measures, including supported axes whose usage is zero."""
    scoped_costs: Mapping[OccurrenceId, ResourceCost] = field(default_factory=dict)
    """Subtree usage with shared resources deduplicated independently within each scope."""

    scoped_resources: Mapping[OccurrenceId, frozenset[ResourceIdentity]] = field(default_factory=dict)
    warnings: tuple[tuple[OccurrenceId, str], ...] = field(default=(), kw_only=True)
    validation: Mapping[str, object] = field(default_factory=dict)
    """Target-owned declarations retained for independent output validation."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "validation", MappingProxyType(dict(self.validation)))
        object.__setattr__(self, "scoped_costs", MappingProxyType(dict(self.scoped_costs)))
        object.__setattr__(self, "scoped_resources", MappingProxyType(dict(self.scoped_resources)))

    @property
    def cost(self) -> ResourceCost:
        return self.additive_cost + self.resources.cost

    @property
    def feasible(self) -> bool:
        return not self.violations


class TargetRules[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT = None](Protocol):
    def offers(
        self, occurrence: SemanticOccurrence[RenderTargetT], context: PlanningContext
    ) -> OfferDiscovery[RenderTargetT, PayloadT]:
        """Discover realizations for an immutable occurrence and planning context.

        Search memoizes discovery within one call. Offers must not depend on the
        order in which other occurrences are explored or on mutable external state.
        """
        ...

    def evaluate(
        self, candidate: CandidateComposition[RenderTargetT, PayloadT], context: PlanningContext
    ) -> Evaluation[ResourceT, PreparationT]: ...

    def build(self, preparation: PreparationT, context: PlanningContext) -> BodyT: ...

    def validate(
        self, body: BodyT, expected: Evaluation[ResourceT, PreparationT], context: PlanningContext
    ) -> None: ...


@runtime_checkable
class TextFlowRules[R, P](Protocol):
    """Exact local costs for text flows whose children concatenate in order.

    Returning a cost declares that this offer adds only display characters and
    components, and that its children have no sibling or placement dependencies.
    Return None when whole-candidate evaluation is needed.
    """

    def text_flow_cost(self, offer: RealizationOffer[R, P], context: PlanningContext) -> tuple[int, int] | None: ...


@runtime_checkable
class AdditiveRegionRules[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT](
    TargetRules[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT], Protocol
):
    """Optional target rules for messages whose pagers add up exactly.

    With several pagers on one message, checking every combination of their pages is a
    product. Rules implementing this let planning measure each region's pages once and
    add their costs. Shared resources and budgets spanning regions still need every
    combination, and planning detects those itself. A pager's navigation must cost the
    same whatever its page holds.
    """

    def adds_regions(self, container: PayloadT) -> bool:
        """Promise that `container` costs the sum of its children, whatever pages they show.

        It must also accept any combination of pages that it accepts one at a time, apart
        from the message's own capacities.
        """
        ...


@runtime_checkable
class SeparableRegionRules[RenderTargetT, PayloadT](Protocol):
    """Optional target rules for paged regions whose costs add up.

    Pages of several regions can then be chosen from separate measurements. This promises
    less than `AdditiveRegionRules`, so the chosen pages still have to be certified.
    """

    def separates_regions(self, root: CandidateComposition[RenderTargetT, PayloadT]) -> bool:
        """Whether every region under `root` costs the same whatever its siblings show.

        This also promises that regions only affect each other through whole-message
        capacities, that a page never gets cheaper or more acceptable by holding more, and
        that any page controls under `root` add to their page without rearranging it. Adding
        costs up may come out too low, which certification catches, but never too high.
        The planner checks for shared resources itself.
        """
        ...


@dataclass(frozen=True, slots=True)
class BuiltComposition[ResourceT, BodyT, PreparationT = None]:
    body: BodyT
    evaluation: Evaluation[ResourceT, PreparationT]
    bindings: Mapping[str, ActionBinding] = field(default_factory=dict)
    forms: Mapping[str, FormBinding[Any]] = field(default_factory=dict)
    layout: LayoutContext | None = field(default=None, kw_only=True)
    choices: tuple[tuple[OccurrenceId, str], ...] = field(default=(), kw_only=True)
    visible_components: frozenset[ComponentPath] = field(default=frozenset(), kw_only=True)
    interaction_owners: Mapping[str, ComponentPath] = field(default_factory=dict, kw_only=True)


def select_composition[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT](
    occurrence: SemanticOccurrence[RenderTargetT],
    rules: TargetRules[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT],
    context: PlanningContext,
    *,
    selections: Mapping[OccurrenceId, str],
) -> CandidateComposition[RenderTargetT, PayloadT] | UnsupportedCapability:
    """Compose explicit choices without running a fit search or deciding page allocations.

    An occurrence with one offer needs no selection entry. Every choice among
    multiple offers must be explicit when composition search is disabled.
    """
    context = replace(context, palette=occurrence.palette) if occurrence.palette is not None else context
    offers = rules.offers(occurrence, context).offers
    if not offers:
        return UnsupportedCapability(
            occurrence.identity, type(occurrence.graph.units[occurrence.reference].value).__name__
        )
    choice = selections.get(occurrence.identity)
    if choice is None and len(offers) == 1:
        selected = offers[0]
    else:
        selected = next((offer for offer in offers if offer.key == choice), None)
        if selected is None:
            message = f"an explicit valid representation is required for {occurrence.identity.path!r}"
            raise LayoutInvariantError(message)
    children: list[CandidateComposition[RenderTargetT, PayloadT]] = []
    for child in selected.children:
        candidate = select_composition(child, rules, context, selections=selections)
        if isinstance(candidate, UnsupportedCapability):
            return candidate
        children.append(candidate)
    return CandidateComposition(selected, tuple(children))


def evaluate_composition[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT](
    candidate: CandidateComposition[RenderTargetT, PayloadT],
    rules: TargetRules[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT],
    context: PlanningContext,
) -> AdmittedComposition[ResourceT, PreparationT] | Evaluation[ResourceT, PreparationT]:
    """Admit and prepare a selection, retaining all shared policy checks."""
    allowed: set[FidelityEffect] = set()
    pending = [candidate]
    seen: set[OccurrenceId] = set()
    budgets: dict[OccurrenceId, Mapping[Axis, int]] = {}
    floors: dict[OccurrenceId, int] = {}
    bindings: dict[str, ActionBinding] = {}
    forms: dict[str, FormBinding[Any]] = {}
    interactions: set[SemanticRef] = set()
    atoms: dict[OccurrenceId, AtomicContract] = {}
    visible_components: set[ComponentPath] = set()
    interaction_owners: dict[str, ComponentPath] = {}
    preflight: list[CandidateViolation] = []
    while pending:
        context.work.consume()
        part = pending.pop()
        identity = part.offer.occurrence.identity
        if identity in seen:
            message = "composition occurrence identities must be globally unique"
            raise LayoutInvariantError(message)
        seen.add(identity)
        allowed.update(part.offer.effects)
        if part.offer.interaction:
            interactions.update(part.offer.occurrence.sources)
        binding, form = part.offer.binding, part.offer.form
        if binding is not None or form is not None:
            owner = next(
                (node.placement for node in part.offer.occurrence.ancestors() if isinstance(node, ComponentPlacement)),
                ROOT,
            )
            if binding is not None:
                if binding.key in bindings:
                    message = f"duplicate visible interaction binding {binding.key!r}"
                    raise LayoutInvariantError(message)
                bindings[binding.key] = binding
                interaction_owners[binding.key] = owner
            if form is not None:
                if form.key in forms:
                    message = f"duplicate visible form binding {form.key!r}"
                    raise LayoutInvariantError(message)
                forms[form.key] = form
                interaction_owners[form.key] = owner
        semantic = part.offer.occurrence.graph.units[part.offer.occurrence.reference].value
        if isinstance(semantic, ComponentPlacement):
            visible_components.add(semantic.placement)
        if isinstance(semantic, AtomicNode) or part.offer.atomic is not None:
            preflight.extend(part.offer.atomic_violations(context))
        if (contract := part.offer.atomic) is not None:
            atoms[identity] = contract
        if isinstance(semantic, Budgeted):
            limits = dict(semantic.limits)
            if semantic.characters is not None:
                floors[identity] = budget_floor(
                    part.offer.occurrence.graph, part.offer.occurrence.reference, part.offer.occurrence.ancestors()
                )
                limits[Axis.DISPLAY_TEXT] = semantic.characters.ceiling
            budgets[identity] = limits
        pending.extend(part.children)
    if preflight:
        return Evaluation(violations=tuple(preflight))
    context.work._evaluations += 1
    if not context.measure_scopes and (budgets or atoms):
        context = replace(context, measure_scopes=True)
    evaluation = rules.evaluate(candidate, context)
    if set(evaluation.effects) - allowed:
        message = "target evaluation introduced an undeclared fidelity effect"
        raise DrawInvariantError(message)
    if evaluation.feasible and (
        set(evaluation.effects) != allowed or evaluation.interactions != frozenset(interactions)
    ):
        message = "target evaluation lost declared effects or visible interaction references"
        raise DrawInvariantError(message)
    if context.forbids(evaluation.effects):
        violation = ConstraintViolation(candidate.offer.occurrence.identity, "strict preservation")
        return replace(evaluation, violations=(*evaluation.violations, violation))
    if not evaluation.feasible:
        return evaluation
    reserved: dict[OccurrenceId, ResourceCost] = {}
    navigation_chars: dict[OccurrenceId, int] = {}

    def reserve(part: CandidateComposition[RenderTargetT, PayloadT]) -> ResourceCost:
        extra = EMPTY_COST
        for child in part.children:
            extra += reserve(child)
        identity = part.offer.occurrence.identity
        navigation_chars[identity] = (
            evaluation.scoped_costs.get(identity, EMPTY_COST).get(Axis.DISPLAY_TEXT)
            if part.offer.occurrence.placement == Placement.NAVIGATION
            else sum(navigation_chars[child.offer.occurrence.identity] for child in part.children)
        )
        if identity in floors:
            context.work.consume()
            if Axis.DISPLAY_TEXT not in evaluation.resource_axes:
                return extra
            actual = (
                evaluation.scoped_costs.get(identity, EMPTY_COST).get(Axis.DISPLAY_TEXT) - navigation_chars[identity]
            )
            extra += ResourceCost({Axis.DISPLAY_TEXT: max(0, floors[identity] - actual - extra.get(Axis.DISPLAY_TEXT))})
        reserved[identity] = extra
        return extra

    extra = reserve(candidate) if floors else EMPTY_COST
    violations: list[CandidateViolation] = [
        CapacityExceeded(candidate.offer.occurrence.identity, axis, used, capacity)
        for axis, used, capacity in (evaluation.cost + extra).over(context.capacities)
    ]
    violations.extend(
        UnsupportedCapability(identity, "character allocation floor")
        for identity in floors
        if Axis.DISPLAY_TEXT not in evaluation.resource_axes
    )
    for identity, contract in atoms.items():
        if evaluation.scoped_costs.get(identity) != contract.total:
            message = "atomic evaluation disagrees with its declared resource cost"
            raise DrawInvariantError(message)
        if evaluation.scoped_resources.get(identity, frozenset()) != frozenset(contract.shared_costs):
            message = "atomic evaluation disagrees with its declared shared resources"
            raise DrawInvariantError(message)
        for resource, cost in contract.shared_costs.items():
            use = evaluation.resources.uses.get(resource)
            if use is None or use.cost != cost:
                message = "atomic evaluation lost a declared shared resource"
                raise DrawInvariantError(message)
    for identity, limits in budgets.items():
        unsupported = limits.keys() - evaluation.resource_axes
        violations.extend(
            UnsupportedCapability(identity, f"resource budget: {axis.value}") for axis in sorted(unsupported)
        )
        supported = {axis: capacity for axis, capacity in limits.items() if axis not in unsupported}
        if not supported:
            continue
        cost = evaluation.scoped_costs.get(identity)
        if cost is None:
            message = f"target evaluation did not measure resources for {identity.path!r}"
            raise DrawInvariantError(message)
        if identity in floors:
            cost = ResourceCost(
                {**cost.values, Axis.DISPLAY_TEXT: max(0, cost.get(Axis.DISPLAY_TEXT) - navigation_chars[identity])}
            )
        violations.extend(
            CapacityExceeded(identity, axis, used, capacity)
            for axis, used, capacity in (cost + reserved.get(identity, EMPTY_COST)).over(supported)
        )
    if violations:
        return replace(evaluation, violations=tuple(violations))
    if evaluation.preparation is None:
        message = "feasible target evaluation did not prepare construction"
        raise DrawInvariantError(message)
    return AdmittedComposition(
        evaluation,
        MappingProxyType(bindings),
        MappingProxyType(forms),
        frozenset(visible_components),
        has_budgets=bool(budgets),
        interaction_owners=MappingProxyType(interaction_owners),
    )


@dataclass(frozen=True, slots=True)
class AdmittedComposition[ResourceT, PreparationT]:
    evaluation: Evaluation[ResourceT, PreparationT]
    bindings: Mapping[str, ActionBinding]
    forms: Mapping[str, FormBinding[Any]]
    visible_components: frozenset[ComponentPath] = frozenset()
    has_budgets: bool = field(default=False, kw_only=True)
    interaction_owners: Mapping[str, ComponentPath] = field(default_factory=dict, kw_only=True)


def construct_composition[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT](
    admitted: AdmittedComposition[ResourceT, PreparationT],
    rules: TargetRules[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT],
    context: PlanningContext,
) -> BuiltComposition[ResourceT, BodyT, PreparationT]:
    """Build admitted immutable preparation and independently validate it."""
    evaluation = admitted.evaluation
    assert evaluation.preparation is not None
    context.work.consume()
    body = rules.build(evaluation.preparation, context)
    context.work.consume()
    rules.validate(body, evaluation, context)
    return BuiltComposition(
        body,
        evaluation,
        admitted.bindings,
        admitted.forms,
        visible_components=admitted.visible_components,
        interaction_owners=admitted.interaction_owners,
    )


def build_composition[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT](
    candidate: CandidateComposition[RenderTargetT, PayloadT],
    rules: TargetRules[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT],
    context: PlanningContext,
) -> BuiltComposition[ResourceT, BodyT, PreparationT] | Evaluation[ResourceT, PreparationT]:
    """Evaluate and validate a fixed selection without publishing state or retrying it."""
    admitted = evaluate_composition(candidate, rules, context)
    if isinstance(admitted, Evaluation):
        return admitted
    return construct_composition(admitted, rules, context)
