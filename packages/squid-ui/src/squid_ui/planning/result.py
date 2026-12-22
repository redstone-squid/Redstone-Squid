"""Planning output and live bindings retained by the delivering host.

Only the scene is serializable. Handlers, resources, diagnostics, and presentation
updates remain here; hosts apply updates only after successfully delivering the scene.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from functools import cached_property
from hashlib import sha256
from typing import TYPE_CHECKING, Any, override

from squid_ui.authoring.presentations import FidelityEffect
from squid_ui.authoring.semantic import Document
from squid_ui.content.assets import Asset
from squid_ui.interactions import ActionBinding
from squid_ui.interactions.forms import FormBinding
from squid_ui.interactions.handlers import bind_handlers
from squid_ui.planning.allocation_policy import SearchDiagnostics
from squid_ui.planning.composition import CertificateScope, OccurrenceId
from squid_ui.planning.resources import EMPTY_COST, ResourceCost, ResourceIdentity
from squid_ui.presentation_state import SessionUpdate
from squid_ui.rules import RuleUse
from squid_ui.scene import Body, Codec, Scene

if TYPE_CHECKING:
    from squid_ui.layout import LayoutContext
    from squid_ui.planning.request import PlanRequest


class PlanSeverity(StrEnum):
    ADAPTATION = "adaptation"
    DEGRADATION = "degradation"
    WARNING = "warning"


class PlanReuse(StrEnum):
    """How much prior planner work produced this result."""

    MISS = "miss"
    EXACT = "exact"
    ALLOCATION = "allocation"


@dataclass(frozen=True, slots=True)
class PlanEvent:
    code: str
    path: str
    message: str
    severity: PlanSeverity = PlanSeverity.ADAPTATION


@dataclass(frozen=True, slots=True)
class RegionReport:
    """The selected allocation and reconciled position of a materialized region."""

    identity: OccurrenceId
    key: str
    allocation: ResourceCost
    pages: int
    page: int
    anchor: str | None
    page_ends: tuple[int, ...] = ()
    """Exclusive end offsets in the region's fragmentable content."""


@dataclass(frozen=True)
class SceneEncoding:
    """Wire fingerprint and byte count, computed together on first use."""

    scene: Scene[Any]

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SceneEncoding):
            return NotImplemented
        return self.scene is other.scene or self.fingerprint == other.fingerprint

    @override
    def __hash__(self) -> int:
        return hash(self.fingerprint)

    @cached_property
    def _summary(self) -> tuple[str, int]:
        data = Codec.dumps(self.scene).encode()
        return sha256(data).hexdigest(), len(data)

    @property
    def cached_fingerprint(self) -> str | None:
        """Return the fingerprint if a consumer has already requested the encoding."""
        summary: tuple[str, int] | None = self.__dict__.get("_summary")
        return summary[0] if summary is not None else None

    @property
    def fingerprint(self) -> str:
        return self._summary[0]

    @property
    def size(self) -> int:
        return self._summary[1]


@dataclass(frozen=True, slots=True)
class PlanReport:
    events: tuple[PlanEvent, ...] = ()
    encoding: SceneEncoding | None = field(default=None, repr=False, kw_only=True)
    regions: tuple[RegionReport, ...] = ()
    search: SearchDiagnostics | None = None
    selected_offers: tuple[tuple[OccurrenceId, str], ...] = ()
    """Offer keys in the chosen composition, keyed by occurrence."""
    rules: tuple[RuleUse, ...] = field(default=(), kw_only=True)
    """Every node a `ui.styled` rule applied to, including forms that were not chosen.

    Text rules are left out, because their matches depend on the translated text.
    """

    @property
    def selected_rules(self) -> tuple[tuple[OccurrenceId, str], ...]:
        """The rule behind each selected form that a rule offered."""
        offered = {(use.key, use.choice): use.rule for use in self.rules if use.choice is not None}
        return tuple(
            (identity, rule)
            for identity, key in self.selected_offers
            if (rule := offered.get((identity.path[-1], key))) is not None
        )

    @property
    def scene_fingerprint(self) -> str:
        return self.encoding.fingerprint if self.encoding is not None else ""


@dataclass(frozen=True, slots=True)
class PlanMetrics:
    """Planner instrumentation kept outside deterministic reports and scene payloads."""

    cache_hit: bool = False
    reuse: PlanReuse = PlanReuse.MISS
    work_used: int = 0
    """Shared search operations in this call, including cache fingerprinting; zero on retained turns."""
    generated_states: int = 0
    target_evaluations: int = 0
    certified_combinations: int = 0
    context_rounds: int = 0
    partition_hint: bool = False
    """A cached partition was offered to search; it still required current certification."""


@dataclass(frozen=True, slots=True)
class PlanResult[BodyT = Body]:
    """A scene and the Python objects needed to deliver it and handle interactions.

    For example, a scene button names an action; the bindings mapping supplies its
    handler. The resources mapping supplies objects such as file sources that
    cannot be included in the scene's serialized description. Only scene crosses
    the codec.

    The report explains the planner's choices, while metrics measure the work it
    did. The frontend must apply session_updates after delivery succeeds to keep
    stored presentation state in step with what the user can see.
    """

    scene: Scene[BodyT]
    bindings: Mapping[str, ActionBinding]
    report: PlanReport
    form_bindings: Mapping[str, FormBinding] = field(default_factory=dict)
    """What each declared form key presents right now, for resolving a late submission."""
    form_plans: Mapping[str, object] = field(default_factory=dict, kw_only=True)
    """Adapter-owned presentation plans, prepared after frontend callbacks are bound."""
    resources: Mapping[ResourceIdentity, object] = field(default_factory=dict)
    metrics: PlanMetrics = field(default_factory=PlanMetrics)
    cost: ResourceCost = field(default=EMPTY_COST, kw_only=True)
    effects: tuple[FidelityEffect, ...] = field(default=(), kw_only=True)
    """Scoped fidelity losses from the selected composition, without a second ranking model."""
    session_updates: tuple[SessionUpdate, ...] = ()
    """Presentation changes to apply only after successful delivery.

    Planning reads session state without committing these changes. The frontend must
    discard them if delivery fails so planning does not move stored page or selection
    values ahead of the display the reader received.
    """

    layout: LayoutContext | None = field(default=None, kw_only=True, compare=False, repr=False)
    certificate: CertificateScope = field(default=CertificateScope.VIEW, kw_only=True)
    visible_components: frozenset[str] | None = field(default=None, kw_only=True)
    query_document: Document[Any, Any] | None = field(default=None, kw_only=True, repr=False, compare=False)
    _interaction_owners: Mapping[str, str] = field(default_factory=dict, kw_only=True, repr=False)
    _choices: tuple[tuple[OccurrenceId, str], ...] = field(default=(), kw_only=True, repr=False, compare=False)

    _select_page: Callable[[Mapping[OccurrenceId, int]], PlanResult[BodyT]] | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        encoding = self.report.encoding
        if encoding is None or encoding.scene is not self.scene:
            object.__setattr__(self, "report", replace(self.report, encoding=SceneEncoding(self.scene)))

    def asset(self, key: str) -> Asset | None:
        """Return the delivery source of the scene asset with this key."""
        resource = self.resources.get(ResourceIdentity("attachment", key))
        return resource if isinstance(resource, Asset) and resource.key == key else None

    @property
    def lossless(self) -> bool:
        """Whether the selected output preserves all authored content."""
        return not self.effects

    def for_page(self, coordinates: Mapping[OccurrenceId, int]) -> PlanResult[BodyT]:
        """Return the requested view, reusing certified pages when possible."""
        if self._select_page is None:
            message = "this result does not support page selection"
            raise ValueError(message)
        selected = self._select_page(coordinates)
        return replace(selected, report=replace(selected.report, rules=self.report.rules))


def prepare_bindings[BodyT: Body, RenderTargetT, AdapterT](
    result: PlanResult[BodyT],
    request: PlanRequest[BodyT, RenderTargetT, AdapterT],
    *,
    consume: Callable[[int], None] | None = None,
) -> PlanResult[BodyT]:
    """Prepare frontend handlers and forms without publishing them."""
    if consume is not None:
        consume(1 + len(result.bindings) + len(result.form_bindings))
    frontend = request.target.adapter.frontend or request.target.adapter.name
    bindings, forms = bind_handlers(
        result.bindings, result.form_bindings, frontend, request.scopes, result._interaction_owners
    )
    result = (
        replace(result, bindings=bindings, form_bindings=forms)
        if bindings is not result.bindings or forms is not result.form_bindings
        else result
    )
    if (prepare_form := request.target.adapter.form_planner) is not None and forms:
        result = replace(
            result,
            form_plans={
                key: prepare_form(
                    binding.spec,
                    target=request.target,
                    localization=request.localization,
                    strict=request.strict or not request.mounted,
                )
                for key, binding in forms.items()
            },
        )
    return result
