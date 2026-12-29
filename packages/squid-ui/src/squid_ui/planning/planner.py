"""Plan a document for a target: the public entry points and the shared composition planner behind them."""

import logging
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import replace
from functools import partial
from itertools import accumulate
from typing import Any

from squid_ui import scene
from squid_ui.authoring.keys import fill_keys
from squid_ui.authoring.semantic import Document, DocumentLike, Group
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.assets import Asset
from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.errors import LayoutInvariantError, LayoutSearchExhaustedError
from squid_ui.pages import PagePosition
from squid_ui.palette import DEFAULT_PALETTE, Palette
from squid_ui.planning.action_projection import BoundAllocation, ControlTable, DetachedPage
from squid_ui.planning.allocation_policy import SearchCompletion, SearchDiagnostics
from squid_ui.planning.caches import ExactPlanCache
from squid_ui.planning.composition import (
    BuiltComposition,
    CertificateScope,
    OccurrenceId,
    PlanningContext,
    SemanticOccurrence,
    TargetRules,
    UnsupportedCapability,
    WorkBudget,
    build_composition,
    select_composition,
)
from squid_ui.planning.composition_input import prepare_composition
from squid_ui.planning.composition_state import RetainedComposition, pages_fingerprint
from squid_ui.planning.contextual import CONTEXT_PHASES, ContextualResolution
from squid_ui.planning.errors import (
    CompositionInfeasibleError,
    CompositionRejectedError,
    CompositionSearchExhaustedError,
    CompositionUnsupportedError,
)
from squid_ui.planning.identity import (
    PreparationKind,
)
from squid_ui.planning.pagination.navigation import NavFactory
from squid_ui.planning.request import (
    DEFAULT_SEARCH_BUDGET,
    AutomaticComposition,
    Composition,
    CompositionOptions,
    FixedComposition,
    PlanRequest,
)
from squid_ui.planning.resources import EMPTY_COST, ResourceCost
from squid_ui.planning.result import (
    PlanEvent,
    PlanMetrics,
    PlanReport,
    PlanResult,
    PlanSeverity,
    RegionReport,
    prepare_bindings,
)
from squid_ui.planning.rules import lower_rules
from squid_ui.planning.search.coordinator import search_composition
from squid_ui.planning.semantic_index import UnsupportedSemanticError, semantic_graph
from squid_ui.planning.target import PlanningTarget
from squid_ui.presentation_state import PresentationState


def plan[RenderTargetT, AdapterT, BodyT: scene.Body](
    rendered: DocumentLike[RenderTargetT],
    *,
    target: PlanningTarget[Any, BodyT, RenderTargetT, AdapterT],
    chrome: Chrome = default_chrome,
    localization: Localization = NEUTRAL,
    palette: Palette = DEFAULT_PALETTE,
    strict: bool = False,
    reservation: ResourceCost = EMPTY_COST,
    positions: Mapping[str, PagePosition] | None = None,
    nav: NavFactory | None = None,
    session: PresentationState | None = None,
    snapshot: ExactPlanCache[BodyT] | None = None,
    composition: Composition[RenderTargetT, BodyT] | None = None,
    search_budget: int | None = None,
    inspect_layout: bool = False,
) -> PlanResult[BodyT]:
    """Choose a target layout and return its Scene, handlers, and planning diagnostics.

    Shared composition selects representations for the authored nodes and checks
    their resource limits. The returned PlanResult keeps the serializable display
    separate from Python handlers and file sources needed by the frontend.

    Planning reads presentation state without changing it. After successful delivery,
    the frontend must apply the result's session_updates so remembered pages and
    selections match the display. Reservations withhold space needed by other content.

    All built-in targets use shared composition and allocation search.
    `composition=CompositionOptions(...)` configures the shared core, with
    optional fixed choices or automatic search. A rejected fixed choice does not
    claim that other representations are infeasible.

    Target rules define supported representations and resource limits. Strict mode
    rejects declared losses, including shortening and omission.

    `snapshot` retains one owner's exact live result. Committed allocations support page
    turns without repeating search. An explicit `search_budget` caps shared operations.
    If composition options also specify a work limit, the smaller limit applies.
    """
    request = PlanRequest(
        target=target,
        chrome=chrome,
        localization=localization,
        palette=palette,
        strict=strict,
        reservation=reservation,
        positions=positions,
        nav=nav,
        session=session,
        search_budget=search_budget,
        inspect_layout=inspect_layout,
        composition=composition,
    )
    return plan_request(rendered, request, snapshot=snapshot)


def plan_request[RenderTargetT, AdapterT, BodyT: scene.Body](
    rendered: DocumentLike[RenderTargetT],
    request: PlanRequest[BodyT, RenderTargetT, AdapterT],
    *,
    snapshot: ExactPlanCache[BodyT] | None = None,
) -> PlanResult[BodyT]:
    """Plan one request: exact replay, retained-allocation reuse, or composition.

    `snapshot` replays and stages one owner's exact result. A cold snapshot replays
    nothing and also disables allocation reuse, giving a reference path with the same
    staging lifecycle.
    """
    reuse = snapshot is None or snapshot.reuse
    if snapshot is not None:
        request = replace(
            request,
            fingerprints=snapshot.fingerprints if reuse else None,
            prepared_fragments=snapshot.prepared_fragments if reuse else None,
        )
        # Dynamic inputs are never staged, so exact replay needs no tree traversal.
        exact = snapshot.replay(rendered, request.exact_key(), request.presentation)
        if exact is not None:
            return exact
    authored_kind = PreparationKind.of(rendered) if snapshot is not None else None
    source = Document.of(rendered)
    # Components key their own content as they render. This covers content planned without one.
    keyed = fill_keys(source.children)
    if any(new is not old for new, old in zip(keyed, source.children, strict=True)):
        source = replace(source, children=keyed)
    authored, uses = lower_rules(source, request.localization)
    document, rules, options = prepare_request(authored, request)
    # A dialect can introduce or remove live nodes while preparing the document.
    kind = authored_kind if authored_kind is not None and document is rendered else PreparationKind.of(document)
    if kind is not PreparationKind.STATIC or (
        authored_kind is not None and authored_kind is not PreparationKind.STATIC
    ):
        snapshot = None
    retained = request.presentation.retained_composition
    result = None
    if reuse and options.automatic and kind is PreparationKind.STATIC and retained is not None:
        result = retained.try_reuse(document, request, options)
    if result is None:
        result = _Planner(
            document,
            request,
            rules,
            options,
            contextual=kind is PreparationKind.CONTEXTUAL,
        ).plan()
    if uses:
        result = replace(result, report=replace(result.report, rules=uses))
    if snapshot is not None:
        snapshot.stage(rendered, request.exact_key(), request.presentation, result)
    return result


_logger = logging.getLogger(__name__)


def prepare_request[RenderTargetT, AdapterT, BodyT: scene.Body](
    document: Document[RenderTargetT], request: PlanRequest[BodyT, RenderTargetT, AdapterT]
) -> tuple[Document[RenderTargetT], TargetRules[RenderTargetT, Any, Any, BodyT, Any], CompositionOptions]:
    """Resolve the rules and options for a request.

    Only the target's own rules under automatic composition prepare the authored input
    first: that preparation is the dialect's vocabulary policy, so custom rules and
    fixed choices see the document as written. A default request derives its search
    allowance from the prepared input.
    """
    composition = request.composition
    if isinstance(composition, FixedComposition):
        return (
            document,
            composition.rules,
            CompositionOptions(composition.selections, work_limit=request.search_budget or DEFAULT_SEARCH_BUDGET),
        )
    options = composition.options if isinstance(composition, AutomaticComposition) else composition
    if options is not None and request.search_budget is not None and request.search_budget < options.work_limit:
        options = replace(options, work_limit=request.search_budget)
    if isinstance(composition, AutomaticComposition):
        assert options is not None
        return document, composition.rules, options
    effective = request.target.reserve(request.reservation)
    if options is not None and not options.automatic:
        return document, effective.dialect.rules(document, effective.limits), options
    prepared = prepare_composition(document, request)
    options = options or CompositionOptions(
        automatic=True,
        work_limit=request.search_budget
        or max(CompositionOptions().work_limit, min(2_000_000, prepared.combinations * 200)),
    )
    if prepared.limitation is not None:
        identity = OccurrenceId(("root",))
        raise CompositionUnsupportedError(
            SearchDiagnostics(
                SearchCompletion.UNSUPPORTED,
                optimal=False,
                work_used=0,
                work_limit=options.work_limit,
                violations=(UnsupportedCapability(identity, prepared.limitation),),
                unsupported=(identity,),
            )
        )
    document = prepared.document
    return document, effective.dialect.rules(document, effective.limits), options


def planning_context[BodyT: scene.Body, RenderTargetT, AdapterT](
    request: PlanRequest[BodyT, RenderTargetT, AdapterT],
    options: CompositionOptions,
    work: WorkBudget,
    assets: tuple[Asset, ...],
) -> PlanningContext:
    effective = request.target.reserve(request.reservation)
    navigation = request.navigation
    return PlanningContext(
        work,
        request.localization,
        request.strict,
        request.palette,
        request.target.capabilities,
        effective.capacities,
        request.chrome,
        navigation,
        # Presentation inputs make even a one-off composition behave like a mounted view.
        request.mounted or request.session is not None or navigation is not None or request.positions is not None,
        assets,
        escape_text=request.target.adapter.escape_text,
        presentation=request.presentation,
        extensions=request.target.extensions,
        limits=effective.limits,
        inspect_layout=request.inspect_layout,
        measure_scopes=False,
        certificate_scope=request.certificate_scope,
        page_overrides=options.pages,
        positions=request.positions or {},
        preserve_content=request.preserve_content,
        prepared_fragments=request.prepared_fragments,
    )


class _Planner[RenderTargetT, AdapterT, BodyT: scene.Body, PayloadT, ResourceT, PreparationT]:
    """Plan one prepared request, escalating from family to view certification.

    A family certificate proves that every page combination fits, so its pages turn
    without planning again. When no family fits, or contextual content depends on
    the view, only the demanded view is certified, and turning its page plans the
    request again with those coordinates.
    """

    def __init__(
        self,
        document: Document[RenderTargetT],
        request: PlanRequest[BodyT, RenderTargetT, AdapterT],
        rules: TargetRules[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT],
        options: CompositionOptions,
        *,
        contextual: bool,
        delivered: Mapping[str, tuple[int, ...]] | None = None,
    ) -> None:
        self.document = document
        self.request = request
        self.rules = rules
        self.options = options
        self.contextual = contextual
        self.delivered = delivered
        """The page ends of the view this one follows, by cursor key, instead of the last delivered ones."""

    def _follow(self, regions: tuple[RegionReport, ...], pages: Mapping[OccurrenceId, int]) -> PlanResult[BodyT]:
        """Plan another page of a view whose page breaks may not hold on it."""
        delivered = {region.key: region.page_ends for region in regions}
        planner = _Planner(
            self.document, self.request, self.rules, self.options, contextual=self.contextual, delivered=delivered
        )
        return planner.plan(pages)

    def plan(self, pages: Mapping[OccurrenceId, int] | None = None) -> PlanResult[BodyT]:
        """Plan the request, or the view at the given page coordinates."""
        options = self.options if pages is None else replace(self.options, pages=pages)
        if self.contextual:
            limit = options.work_limit
            if self.request.search_budget is None and self.request.composition is None:
                # The derived limit is for planning once, and contextual content takes several rounds.
                limit = max(limit, min(limit * CONTEXT_PHASES, 2_000_000))
            resolver = ContextualResolution[RenderTargetT, BodyT](
                self.document, work_limit=limit, localization=self.request.localization
            )
            result = resolver.solve(self, options, self.request.certificate_scope)
        else:
            work = WorkBudget(options.work_limit)
            result = self.attempt(self.document, options, self.request.certificate_scope, work)
        # Contextual output was resolved for this view; its pages cannot be presented without replanning.
        if self.contextual or (options.automatic and result.certificate is CertificateScope.VIEW):
            return replace(result, _select_page=partial(self._follow, result.report.regions))
        return result

    def attempt(
        self,
        document: Document[RenderTargetT],
        options: CompositionOptions,
        scope: CertificateScope,
        work: WorkBudget,
        *,
        phase: int | None = None,
    ) -> PlanResult[BodyT]:
        """Certify the pages that `scope` covers, or only the demanded view if they cannot all fit.

        An unavoidable overflow rules out every view too. `phase` bounds each
        certification's share of the work.
        """
        cuts = self._delivered_cuts(document) if scope is not CertificateScope.FAMILY else {}
        if scope is not CertificateScope.VIEW:
            request = replace(
                self.request, certificate_scope=scope, inspect_layout=self.request.inspect_layout or self.contextual
            )
            try:
                with work.allowance(phase) if phase is not None else nullcontext():
                    return _plan_once(document, request, self.rules, options, work=work, delivered_cuts=cuts)
            except (CompositionInfeasibleError, CompositionUnsupportedError) as error:
                if error.diagnostics.unavoidable_overflow:
                    raise
        request = replace(self.request, certificate_scope=CertificateScope.VIEW, inspect_layout=True)
        if cuts := cuts or self._delivered_cuts(document):
            try:
                with work.allowance(phase) if phase is not None else nullcontext():
                    return _plan_once(document, request, self.rules, options, work=work, delivered_cuts=cuts)
            except CompositionInfeasibleError, CompositionUnsupportedError:
                # What follows the last page does not fit. Later content still might.
                pass
        with work.allowance(phase) if phase is not None else nullcontext():
            return _plan_once(document, request, self.rules, options, work=work)

    def moves_pages(self, document: Document[RenderTargetT], result: PlanResult[BodyT]) -> bool:
        """Whether the open page no longer starts where the delivered page before it ended."""
        delivered = self._delivered_cuts(document)
        return any(
            ends[: region.page] != region.page_ends[: region.page]
            for region in result.report.regions
            # A different number of units means different content, which starts afresh.
            if (ends := delivered.get(region.key, ())) and ends[-1] == region.page_ends[-1]
        )

    def _delivered_cuts(self, document: Document[RenderTargetT]) -> Mapping[str, tuple[int, ...]]:
        """The delivered display's page ends by cursor key, if it shows this same document."""
        if self.delivered is not None:
            return self.delivered
        layout = self.request.presentation.region_layout
        if layout is None or not any(len(region.page_sizes) > 1 for region in layout.allocations):
            return {}
        if pages_fingerprint(document, self.request) not in layout.fingerprints:
            return {}
        return {region.key: tuple(accumulate(region.page_sizes)) for region in layout.allocations}


def _plan_once[RenderTargetT, AdapterT, BodyT: scene.Body, PayloadT, ResourceT, PreparationT](
    document: Document[RenderTargetT],
    request: PlanRequest[BodyT, RenderTargetT, AdapterT],
    rules: TargetRules[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT],
    options: CompositionOptions,
    *,
    work: WorkBudget,
    delivered_cuts: Mapping[str, tuple[int, ...]] | None = None,
) -> PlanResult[BodyT]:
    automatic = options.automatic
    selections = options.selections
    context = replace(planning_context(request, options, work, document.assets), delivered_cuts=delivered_cuts or {})
    if not automatic and (document.assets or request.positions or request.nav is not None):
        violation = UnsupportedCapability(
            OccurrenceId(("root",)),
            "composition does not support document assets or mounted pagination inputs; use composition.pages",
        )
        raise CompositionRejectedError((violation,))
    try:
        graph = semantic_graph(Group(document.children, key=document.key or "@document"), consume=context.work.consume)
    except LayoutSearchExhaustedError as error:
        if not automatic:
            raise
        diagnostics = SearchDiagnostics(
            SearchCompletion.EXHAUSTED, optimal=False, work_used=context.work.spent, work_limit=context.work.limit
        )
        _logger.debug("Composition search exhausted during preprocessing: %s", diagnostics)
        raise CompositionSearchExhaustedError(diagnostics) from error
    except UnsupportedSemanticError as error:
        if automatic:
            raise CompositionUnsupportedError(
                SearchDiagnostics(
                    SearchCompletion.UNSUPPORTED,
                    optimal=False,
                    work_used=context.work.spent,
                    work_limit=context.work.limit,
                    violations=(UnsupportedCapability(OccurrenceId(("root",)), error.kind),),
                    unsupported=(OccurrenceId(("root",)),),
                )
            ) from error
        raise CompositionRejectedError((UnsupportedCapability(OccurrenceId(("root",)), error.kind),)) from error
    root = next(ref for ref, unit in graph.units.items() if unit.parent is None)
    if automatic:
        controls = ControlTable.of(graph) if request.custom_rules is None else ControlTable({}, {})

        def finalize(
            built: BuiltComposition[ResourceT, BodyT, PreparationT], work_context: PlanningContext
        ) -> DetachedPage[BodyT]:
            # Handlers are bound once, when a page is presented, not for every certified page.
            output = replace(_output(built, request, work_context, ()), certificate=request.certificate_scope)
            return DetachedPage.detach(output, controls)

        try:
            result = search_composition(
                SemanticOccurrence(OccurrenceId(("root",)), graph, root),
                rules,
                context,
                finalize=finalize,
                selections=selections,
                policies=options.policies,
                partitions=options.partitions,
                excluded=options.excluded,
            )
        except CompositionSearchExhaustedError as error:
            _logger.debug("Composition search exhausted without a certified layout: %s", error.diagnostics)
            raise
        if result.diagnostics.completion == SearchCompletion.EXHAUSTED:
            _logger.debug(
                "Composition search returned a certified layout with unproven optimality: %s", result.diagnostics
            )
        if request.certificate_scope is CertificateScope.VIEW:
            options = replace(options, pages=dict(result.allocation.pages[0].coordinates))
            result = replace(result, diagnostics=replace(result.diagnostics, optimal=False))
        metrics = PlanMetrics(
            work_used=result.diagnostics.work_used,
            generated_states=result.diagnostics.generated_states,
            target_evaluations=result.diagnostics.target_evaluations,
            certified_combinations=result.diagnostics.certified_combinations,
        )
        report = PlanReport(search=result.diagnostics, selected_offers=result.allocation.selection)
        allocation = BoundAllocation(result.allocation, controls, request)
        return RetainedComposition.prepare(
            document,
            request,
            options,
            allocation,
            report,
            metrics,
            graph,
            pages_fingerprint(document, request) if allocation.regions else "",
        ).present(options=options)
    candidate = select_composition(
        SemanticOccurrence(OccurrenceId(("root",)), graph, root), rules, context, selections=selections
    )
    if isinstance(candidate, UnsupportedCapability):
        raise CompositionRejectedError((candidate,))
    pending = [candidate]
    selected_offers: dict[OccurrenceId, str] = {}
    events: list[PlanEvent] = []
    while pending:
        context.work.consume()
        part = pending.pop()
        identity = part.offer.occurrence.identity
        selected_offers[identity] = part.offer.key
        events.append(PlanEvent("composition.selection", "/".join(identity.path), part.offer.key))
        pending.extend(reversed(part.children))
    if selections.keys() - selected_offers.keys():
        message = "composition selections contain an unknown occurrence"
        raise LayoutInvariantError(message)
    built = build_composition(candidate, rules, context)
    if not isinstance(built, BuiltComposition):
        raise CompositionRejectedError(built.violations)
    output = _output(built, request, context, tuple(events))
    output = replace(output, report=replace(output.report, selected_offers=tuple(selected_offers.items())))
    return prepare_bindings(output, request)


def _output[RenderTargetT, AdapterT, BodyT: scene.Body, ResourceT, PreparationT](
    built: BuiltComposition[ResourceT, BodyT, PreparationT],
    request: PlanRequest[BodyT, RenderTargetT, AdapterT],
    context: PlanningContext,
    selection_events: tuple[PlanEvent, ...],
) -> PlanResult[BodyT]:
    context.work.consume(
        1 + len(built.evaluation.resources.uses) + len(built.evaluation.effects) + len(built.evaluation.text)
    )
    events = list(selection_events)
    events.extend(
        PlanEvent("composition.warning", "/".join(identity.path), warning, PlanSeverity.WARNING)
        for identity, warning in built.evaluation.warnings
    )
    if not isinstance(built.body, request.target.body_type):
        message = "composition rules constructed a body for another target"
        raise LayoutInvariantError(message)
    resources = {identity: use.value for identity, use in built.evaluation.resources.uses.items()}
    assets: list[scene.Asset] = []
    for identity, value in resources.items():
        if identity.kind == "attachment":
            if not isinstance(value, Asset) or identity.key != value.key:
                message = f"attachment {identity.key!r} must supply an Asset with the same key"
                raise LayoutInvariantError(message)
            assets.append(scene.Asset.from_source(value))
    output = scene.Scene(scene.Codec.protocol, request.target.id, request.target.version, built.body, tuple(assets))
    effects = built.evaluation.effects
    events.extend(
        PlanEvent("composition.effect", "/".join(effect.source.keys), type(effect).__name__, PlanSeverity.DEGRADATION)
        for effect in effects
    )
    return PlanResult(
        output,
        built.bindings,
        PlanReport(tuple(events)),
        form_bindings=built.forms,
        resources=resources,
        metrics=PlanMetrics(work_used=context.work.spent),
        cost=built.evaluation.cost,
        effects=effects,
        layout=built.layout,
        _choices=built.choices,
        _interaction_owners=built.interaction_owners,
        visible_components=built.visible_components,
    )
