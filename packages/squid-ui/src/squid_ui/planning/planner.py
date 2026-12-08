"""Plan a document for a target: the public entry points and the shared composition planner behind them."""

import logging
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import replace
from typing import Any

from squid_ui import scene
from squid_ui.authoring.semantic import Document, DocumentLike, Group
from squid_ui.chrome import DEFAULT_CHROME, Chrome
from squid_ui.content.assets import Asset
from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.errors import LayoutError, LayoutInvariantError, LayoutSearchExhaustedError
from squid_ui.pages import PagePosition
from squid_ui.palette import DEFAULT_PALETTE, Palette
from squid_ui.planning.action_projection import BoundAllocation, ControlTable, DetachedPage
from squid_ui.planning.allocation_policy import SearchCompletion, SearchDiagnostics
from squid_ui.planning.caches import ExactPlanCache, PartitionHintCache
from squid_ui.planning.composition import (
    BuiltComposition,
    CandidateViolation,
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
from squid_ui.planning.composition_search import (
    CompositionInfeasibleError,
    CompositionSearchExhaustedError,
    CompositionUnsupportedError,
    search_composition,
)
from squid_ui.planning.composition_state import RetainedComposition
from squid_ui.planning.contextual import ContextualResolution
from squid_ui.planning.identity import (
    PreparationKind,
    planning_fingerprints,
    stable_fingerprint,
)
from squid_ui.planning.pagination.navigation import PlannedNav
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
    prepare_bindings,
)
from squid_ui.planning.semantic_index import UnsupportedSemanticError, semantic_graph
from squid_ui.planning.target import PlanningTarget
from squid_ui.presentation_state import PresentationState


def plan[RenderTargetT, AdapterT, BodyT: scene.Body](
    rendered: DocumentLike[RenderTargetT],
    *,
    target: PlanningTarget[Any, BodyT, RenderTargetT, AdapterT],
    chrome: Chrome = DEFAULT_CHROME,
    localization: Localization = NEUTRAL,
    palette: Palette = DEFAULT_PALETTE,
    strict: bool = False,
    reservation: ResourceCost = EMPTY_COST,
    positions: Mapping[str, PagePosition] | None = None,
    nav: PlannedNav | None = None,
    session: PresentationState | None = None,
    cache: PartitionHintCache | None = None,
    snapshot: ExactPlanCache[BodyT] | None = None,
    composition: Composition[RenderTargetT, BodyT] | None = None,
    search_budget: int = DEFAULT_SEARCH_BUDGET,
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

    `cache` retains callback-free partition hints, which require current certification.
    `snapshot` retains one owner's exact live result. Committed allocations support page
    turns without repeating search. An explicit search_budget bounds shared operations.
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
    return plan_request(rendered, request, cache=cache, snapshot=snapshot)


def plan_request[RenderTargetT, AdapterT, BodyT: scene.Body](
    rendered: DocumentLike[RenderTargetT],
    request: PlanRequest[BodyT, RenderTargetT, AdapterT],
    *,
    cache: PartitionHintCache | None = None,
    snapshot: ExactPlanCache[BodyT] | None = None,
) -> PlanResult[BodyT]:
    """Plan one request: exact replay, retained-allocation reuse, or composition.

    `snapshot` replays and stages one owner's exact result. A cold snapshot replays
    nothing and also disables allocation reuse and partition hints, giving a reference
    path with the same staging lifecycle.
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
    authored_kind = PreparationKind.of(rendered) if cache is not None or snapshot is not None else None
    document, rules, options = _prepare(rendered, request)
    # A dialect can introduce or remove live nodes while preparing the document.
    kind = authored_kind if authored_kind is not None and document is rendered else PreparationKind.of(document)
    if kind is not PreparationKind.STATIC or (
        authored_kind is not None and authored_kind is not PreparationKind.STATIC
    ):
        cache = None
        snapshot = None
    retained = request.presentation.retained_composition
    if (
        reuse
        and options.automatic
        and kind is PreparationKind.STATIC
        and retained is not None
        and retained.matches(document, request, options)
    ):
        result = retained.reuse(document, request, options)
    else:
        result = _Planner(
            document,
            request,
            rules,
            options,
            cache if reuse and options.automatic else None,
            contextual=kind is PreparationKind.CONTEXTUAL,
        ).plan()
    if snapshot is not None:
        snapshot.stage(rendered, request.exact_key(), request.presentation, result)
    return result


_logger = logging.getLogger(__name__)


class CompositionRejectedError(LayoutError):
    """The explicit candidate failed; other choices have not been searched."""

    def __init__(self, violations: tuple[CandidateViolation, ...]) -> None:
        self.violations = violations
        super().__init__(f"explicit composition rejected: {violations!r}")


def _prepare[RenderTargetT, AdapterT, BodyT: scene.Body](
    rendered: DocumentLike[RenderTargetT], request: PlanRequest[BodyT, RenderTargetT, AdapterT]
) -> tuple[Document[RenderTargetT], TargetRules[RenderTargetT, Any, Any, BodyT, Any], CompositionOptions]:
    """Resolve the rules and options for a request.

    Only the target's own rules under automatic composition prepare the authored input
    first: that preparation is the dialect's vocabulary policy, so custom rules and
    fixed choices see the document as written. A default request derives its search
    allowance from the prepared input.
    """
    document = Document.of(rendered)
    composition = request.composition
    if isinstance(composition, FixedComposition):
        return document, composition.rules, CompositionOptions(composition.selections, work_limit=request.search_budget)
    if isinstance(composition, AutomaticComposition):
        return document, composition.rules, composition.options
    effective = request.target.reserve(request.reservation)
    if composition is not None and not composition.automatic:
        return document, effective.dialect.rules(document, effective.limits), composition
    prepared = prepare_composition(document, request)
    if prepared.limitation is not None:
        identity = OccurrenceId(("root",))
        raise CompositionUnsupportedError(
            SearchDiagnostics(
                SearchCompletion.UNSUPPORTED,
                optimal=False,
                work_used=0,
                work_limit=composition.work_limit if composition is not None else request.search_budget,
                violations=(UnsupportedCapability(identity, prepared.limitation),),
                unsupported=(identity,),
            )
        )
    document = prepared.document
    options = composition or CompositionOptions(
        automatic=True,
        work_limit=(
            max(CompositionOptions().work_limit, min(2_000_000, prepared.combinations * 200))
            if request.search_budget == DEFAULT_SEARCH_BUDGET
            else request.search_budget
        ),
    )
    return document, effective.dialect.rules(document, effective.limits), options


def _context[BodyT: scene.Body, RenderTargetT, AdapterT](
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
        measure_scopes=request.inspect_layout,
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
        cache: PartitionHintCache | None,
        *,
        contextual: bool,
    ) -> None:
        self.document = document
        self.request = request
        self.rules = rules
        self.options = options
        self.cache = cache
        self.contextual = contextual

    def plan(self, pages: Mapping[OccurrenceId, int] | None = None) -> PlanResult[BodyT]:
        """Plan the request, or the view at the given page coordinates."""
        options = self.options if pages is None else replace(self.options, pages=pages)
        if self.contextual:
            resolver = ContextualResolution[RenderTargetT, BodyT](
                self.document, work_limit=options.work_limit, localization=self.request.localization
            )
            result = resolver.solve(self, options, self.request.certificate_scope)
        else:
            work = WorkBudget(options.work_limit)
            result = self.attempt(self.document, options, self.request.certificate_scope, work, cache=self.cache)
        # Contextual output was resolved for this view; its pages cannot be presented without replanning.
        if self.contextual or (options.automatic and result.certificate is CertificateScope.VIEW):
            return replace(result, _select_page=self.plan)
        return result

    def attempt(
        self,
        document: Document[RenderTargetT],
        options: CompositionOptions,
        scope: CertificateScope,
        work: WorkBudget,
        *,
        phase: int | None = None,
        cache: PartitionHintCache | None = None,
    ) -> PlanResult[BodyT]:
        """Certify the page family, or only the demanded view if no family fits.

        An unavoidable overflow rules out every view too. `phase` bounds each
        certification's share of the work.
        """
        request = replace(
            self.request, certificate_scope=scope, inspect_layout=self.request.inspect_layout or self.contextual
        )
        try:
            with work.allowance(phase) if phase is not None else nullcontext():
                return _plan_once(document, request, self.rules, options, cache, work=work)
        except CompositionInfeasibleError as error:
            if scope is CertificateScope.VIEW or error.diagnostics.unavoidable_overflow:
                raise
        request = replace(request, certificate_scope=CertificateScope.VIEW, inspect_layout=True)
        with work.allowance(phase) if phase is not None else nullcontext():
            return _plan_once(document, request, self.rules, options, None, work=work)


def _plan_once[RenderTargetT, AdapterT, BodyT: scene.Body, PayloadT, ResourceT, PreparationT](
    document: Document[RenderTargetT],
    request: PlanRequest[BodyT, RenderTargetT, AdapterT],
    rules: TargetRules[RenderTargetT, PayloadT, ResourceT, BodyT, PreparationT],
    options: CompositionOptions,
    cache: PartitionHintCache | None,
    *,
    work: WorkBudget,
) -> PlanResult[BodyT]:
    automatic = options.automatic
    selections = options.selections
    context = _context(request, options, work, document.assets)
    if not automatic and (document.assets or request.positions or request.nav is not None):
        violation = UnsupportedCapability(
            OccurrenceId(("root",)),
            "composition does not support document assets or mounted pagination inputs; use composition.pages",
        )
        raise CompositionRejectedError((violation,))
    document_fingerprint = ""
    cache_key = ""
    hint_found = False

    def lookup_partitions() -> Mapping[OccurrenceId, tuple[int, ...]] | None:
        nonlocal document_fingerprint, cache_key, hint_found
        assert cache is not None
        document_fingerprint, cache_key = planning_fingerprints(
            document, replace(options, pages={}), consume=context.work.consume, cache=request.fingerprints
        )
        hint = cache.partition_hint(cache_key)
        hint_found = hint is not None
        return hint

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
        controls = ControlTable.of(graph)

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
                partition_hint=lookup_partitions if cache is not None else None,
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
            partition_hint=hint_found,
            work_used=result.diagnostics.work_used,
            generated_states=result.diagnostics.generated_states,
            target_evaluations=result.diagnostics.target_evaluations,
            certified_combinations=result.diagnostics.certified_combinations,
        )
        report = PlanReport(search=result.diagnostics, selected_offers=result.allocation.selection)
        allocation = BoundAllocation(result.allocation, controls, request)
        if allocation.regions and not document_fingerprint:
            document_fingerprint = stable_fingerprint((document,), cache=request.fingerprints)
        presented = RetainedComposition.prepare(
            document,
            request,
            options,
            allocation,
            report,
            metrics,
            graph,
            document_fingerprint if allocation.regions else "",
        ).present(options=options)
        if cache is not None and allocation.regions:
            cache.remember_partitions(
                cache_key, {key: region.cuts for key, region in result.allocation.regions.items()}
            )
        return presented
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
    if not isinstance(built.body, request.target.body_type):
        message = "composition rules constructed a body for another target"
        raise LayoutInvariantError(message)
    resources = {
        f"asset:{identity.key}" if identity.kind == "attachment" else identity.key: use.value
        for identity, use in built.evaluation.resources.uses.items()
    }
    if len(resources) != len(built.evaluation.resources.uses):
        message = "composition resources have colliding delivery keys"
        raise LayoutInvariantError(message)
    assets = tuple(
        scene.Asset(key=value.key, name=value.name, media_type=value.media_type)
        for value in resources.values()
        if isinstance(value, Asset)
    )
    output = scene.Scene(scene.Codec.protocol, request.target.id, request.target.version, built.body, assets)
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
        visible_components=built.visible_components,
    )
