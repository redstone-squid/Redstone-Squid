"""Build region navigation and stable identities for composed controls."""

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Any, cast
from urllib.parse import quote

from squid_i18n import tree
from squid_ui.authoring import adaptations
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import (
    SemanticRef,
)
from squid_ui.authoring.semantic import Document, DocumentLike
from squid_ui.content.text import TextLike, resolve_text
from squid_ui.errors import LayoutInvariantError
from squid_ui.factories.containers import context as contextual
from squid_ui.interactions import ActionBinding
from squid_ui.interactions.forms import FormBinding
from squid_ui.layout import Known, LayoutContext
from squid_ui.native import NativeValue
from squid_ui.planning import controls
from squid_ui.planning.composition import (
    CandidateComposition,
    ContextualChrome,
    FragmentCoverage,
    OccurrenceId,
    Placement,
    PlanningContext,
    RealizationOffer,
    SemanticOccurrence,
)
from squid_ui.planning.composition_input import RootRegion
from squid_ui.planning.interaction_handlers import ChoiceCommit, PresentForm, SelectChoices
from squid_ui.planning.interaction_semantics import DisclosureToggle, ItemBack, NavigationChoice
from squid_ui.planning.pagination.navigation import PlannedNav, default_nav
from squid_ui.planning.realizations import (
    ActionsRealization,
    ControlRealization,
    Realization,
    SelectRealization,
    TextRealization,
)
from squid_ui.planning.semantic_index import UnsupportedSemanticError
from squid_ui.target_types import Capability

_FORM_CAPABILITIES = frozenset({Capability.FORMS_MODAL, Capability.FORMS_INLINE})


@dataclass(frozen=True, slots=True)
class _PaginationContent:
    factory: PlannedNav | None
    footer: Callable[[LayoutContext], TextLike] | None
    page_footer: Callable[[int, int], TextLike] | None = None

    def __call__(self, ctx: LayoutContext) -> DocumentLike[Any, Any]:
        region = ctx.region()
        navigation = region.navigation
        if navigation is None or not (navigation.has_previous or navigation.has_next):
            return ()
        selection = region.selection.require()
        total = region.page_count
        label = None
        if self.footer is not None:
            label = self.footer(ctx)
        elif selection is not None and isinstance(selection.number, Known) and isinstance(total, Known):
            label = (self.page_footer or navigation.chrome.page_footer)(selection.number.value, total.value)
        footer = (sem.Paragraph(label, key="footer"),) if label is not None else ()
        controls = self.factory(navigation) if self.factory is not None else ()
        return (*footer, *cast(tuple[sem.LayoutNode[Any, Any], ...], tuple(controls)))


@dataclass(frozen=True, slots=True)
class _PaginationRealization[R]:
    occurrence: SemanticOccurrence[R]
    disabled_controls: bool

    def __call__(
        self, document: Document[R, Any], context: PlanningContext
    ) -> tuple[CandidateComposition[R, Realization], ...]:
        if document.assets or document.key is not None:
            message = "pagination chrome cannot declare document assets or identity"
            raise UnsupportedSemanticError(message)
        result: list[CandidateComposition[R, Realization]] = []
        for index, node in enumerate(document.children):
            identity = OccurrenceId(
                (
                    *self.occurrence.identity.path,
                    "@navigation",
                    str(index),
                )
            )
            placed = replace(
                self.occurrence,
                identity=identity,
                placement=Placement.NAVIGATION,
                fragment=FragmentCoverage(self.occurrence.identity, 0, 0, frozenset()),
            )
            candidate = navigation_candidate(node, placed, context, disabled_controls=self.disabled_controls)
            result.append(candidate)
        return tuple(result)


def pagination_chrome[R](
    occurrence: SemanticOccurrence[R],
    context: PlanningContext,
    disabled_controls: bool,
    footer: Callable[[LayoutContext], TextLike] | None = None,
    *,
    default_controls: bool = False,
    page_footer: Callable[[int, int], TextLike] | None = None,
) -> ContextualChrome[R, Realization]:
    """Navigation chrome for a paged region. `page_footer` replaces the chrome's "Page n of m"."""
    factory = context.navigation or (default_nav if default_controls or not context.mounted else None)
    return ContextualChrome(
        contextual(_PaginationContent(factory, footer, page_footer), key="@pagination"),
        _PaginationRealization(occurrence, disabled_controls),
    )


def navigation_candidate[R](
    node: object, occurrence: SemanticOccurrence[R], context: PlanningContext, *, disabled_controls: bool = True
) -> CandidateComposition[R, Realization]:
    """Expose target-independent navigation actions before resource certification."""
    if isinstance(node, NativeValue):
        return node.semantics.navigation_candidate(node, occurrence, context, disabled_controls=disabled_controls)
    context.work.consume()
    children = ()
    binding = None
    form = None
    if isinstance(node, sem.Paragraph):
        payload = TextRealization(resolve_text(node.content, context.localization).nodes)
    elif isinstance(node, sem.Actions):
        payload = ActionsRealization(navigation=True)
        children = tuple(
            navigation_candidate(
                child, replace(occurrence, identity=OccurrenceId((*occurrence.identity.path, str(index)))), context
            )
            for index, child in enumerate(node.items)
            if (disabled_controls or not isinstance(child, sem.Action | sem.RoutedAction) or child.available)
            and (not isinstance(child, sem.FormTrigger) or _FORM_CAPABILITIES.intersection(context.capabilities))
        )
    elif isinstance(node, sem.Action | sem.RoutedAction):
        label = "".join(tree.plain(part) for part in resolve_text(node.label, context.localization).nodes)
        payload = ControlRealization(
            label,
            controls.Action(node.key, node.mode) if isinstance(node, sem.Action) else controls.Route(node.route_id),
            style=controls.button_style(node.tone, node.emphasis),
            disabled=not node.available,
        )
        if isinstance(node, sem.Action):
            binding = ActionBinding(
                node.key,
                node.on_trigger,
                node.mode,
                guard=node.guard,
                busy=node.busy,
                label=node.label,
                record=node.record,
            )
    elif isinstance(node, sem.FormTrigger):
        spec = node.spec.adapt(context.capabilities)
        form = FormBinding(node.key, spec, node.label, node.record, unavailable=node.unavailable)
        payload = ControlRealization(
            "".join(tree.plain(part) for part in resolve_text(node.label, context.localization).nodes),
            controls.Action(node.key, node.mode),
            style=controls.button_style(node.tone, node.emphasis),
            disabled=not node.available,
        )
        binding = ActionBinding(
            node.key,
            PresentForm(spec, node.key, node.label, node.record),
            node.mode,
            guard=node.guard,
            label=node.label,
        )
    elif isinstance(node, sem.Choices | sem.RoutedChoices):
        selected = node.selected if isinstance(node, sem.RoutedChoices) else node.selection.value
        options = tuple(
            controls.Option(
                "".join(tree.plain(part) for part in resolve_text(item.label, context.localization).nodes),
                item.key,
                default=item.key in selected,
            )
            for item in node.choices
        )
        placeholder = (
            "".join(tree.plain(part) for part in resolve_text(node.placeholder, context.localization).nodes)
            if node.placeholder is not None
            else None
        )
        payload = SelectRealization(
            controls.Select(
                options, controls.Route(node.route_id), placeholder, node.minimum, node.maximum, not node.available
            )
            if isinstance(node, sem.RoutedChoices)
            else controls.Select(
                options,
                controls.Action(node.key),
                placeholder,
                min_values=node.minimum,
                max_values=node.maximum,
                disabled=not node.available,
            ),
            navigation=True,
        )
        if isinstance(node, sem.Choices):
            binding = ActionBinding(node.key, SelectChoices(ChoiceCommit(node.selection, selected)))
    else:
        message = f"navigation {type(node).__name__}"
        raise UnsupportedSemanticError(message)
    return CandidateComposition(
        RealizationOffer[R, Realization](
            occurrence,
            "navigation",
            payload,
            tuple(child.offer.occurrence for child in children),
            binding=binding,
            form=form,
        ),
        children,
    )


def cursor_key[RenderTargetT](occurrence: SemanticOccurrence[RenderTargetT], *, item: str | None = None) -> str:
    """Name the cursor of the region that an occurrence's unit paginates.

    Offers name their region contracts with it, and presentation uses it to keep the
    cursors of regions a closed disclosure hides. `item` names an Items unit's detail
    pager for that item instead of its overview. A Paginated region, or a Paged one
    nested in another, is keyed by its source path without layout-policy wrappers.
    """
    value = occurrence.graph.units[occurrence.reference].value
    if isinstance(value, sem.Items):
        return f"{value.key}.items" if item is None else f"{value.key}.{item}.detail"
    if isinstance(value, sem.Navigation):
        return f"{value.key}.destinations"
    if isinstance(value, sem.Choices):
        return f"{value.key}.choices"
    if isinstance(value, sem.Actions):
        return f"{value.key}.actions"
    if isinstance(value, sem.List):
        return value.key
    if not isinstance(value, sem.Paginated | adaptations.Paged):
        message = f"{type(value).__name__} has no cursor"
        raise LayoutInvariantError(message)
    if isinstance(value, RootRegion) or (
        not isinstance(value, sem.Paginated)
        and not any(
            isinstance(ancestor, sem.Paginated) and not isinstance(ancestor, RootRegion)
            for ancestor in occurrence.ancestors()
        )
    ):
        return value.key
    if occurrence.origin is not None:
        return "$/" + "/".join(quote(key, safe="") for key in occurrence.page_source.keys[1:])
    parts: list[str] = []
    ref: SemanticRef | None = occurrence.reference
    while ref is not None:
        unit = occurrence.graph.units[ref]
        if unit.parent is not None and not isinstance(
            unit.value,
            adaptations.Budgeted
            | adaptations.KeepWithNext
            | adaptations.Unbreakable
            | adaptations.Truncated
            | adaptations.Spilled
            | adaptations.BestEffort
            | adaptations.Intact
            | RootRegion,
        ):
            parts.append(quote(ref.keys[-1], safe=""))
        ref = unit.parent
    return "$/" + "/".join(reversed(parts))


def control_key[RenderTargetT](
    occurrence: SemanticOccurrence[RenderTargetT], *, consume: Callable[[int], None] | None = None
) -> str:
    """Resolve an authored control's identity independently of its live callback."""
    sources = occurrence.sources
    if occurrence.origin is None and isinstance(
        occurrence.graph.units[occurrence.reference].value, sem.Navigation | sem.Items
    ):
        sources = frozenset({occurrence.reference})
    if len(sources) == 1 and occurrence.origin is None:
        source = next(iter(sources))
        key = source.keys[-1]
        source_key = key
        value = occurrence.graph.units[source].value
        # A rowed choice's button sits in a row under its Choices and is named after both.
        row = occurrence.graph.units[source].parent
        owner = occurrence.graph.units[row].parent if row is not None else None
        if owner is not None and isinstance(choices := occurrence.graph.units[owner].value, sem.Choices):
            key = f"{choices.key}.{key}"
        if isinstance(value, DisclosureToggle):
            source_key = value.details.key
            key = f"{source_key}.toggle"
        elif isinstance(value, NavigationChoice):
            source_key = value.navigation.key
            key = f"{source_key}.{value.option.key}"
        elif isinstance(value, ItemBack):
            source_key = value.items.key
            key = f"{source_key}.back"
        elif isinstance(value, sem.Items):
            key += ".focus"
        if consume is not None:
            consume(len(occurrence.graph.units))
        if not key.startswith("@"):
            names = occurrence.graph.name_counts
            matches = names.get(source_key, 0)
            if source_key != key:
                matches += names.get(key, 0)
            if matches == 1:
                return key
    return grouped_control_key(occurrence)


def grouped_control_key[RenderTargetT](occurrence: SemanticOccurrence[RenderTargetT]) -> str:
    """Identify a grouped control from its complete semantic source scope."""
    encoded = json.dumps(sorted(ref.keys for ref in occurrence.sources), ensure_ascii=True)
    return "composition." + sha256(encoded.encode()).hexdigest()[:32]
