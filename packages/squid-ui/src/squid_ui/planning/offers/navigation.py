"""Build region navigation and stable identities for composed controls."""

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Any, cast
from urllib.parse import quote

from squid_ui.authoring import adaptations
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import (
    SemanticRef,
)
from squid_ui.authoring.semantic import Document, DocumentLike
from squid_ui.content.text import Text, TextLike
from squid_ui.errors import LayoutInvariantError
from squid_ui.factories.containers import context as contextual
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
from squid_ui.planning.control_bindings import action_binding, form_binding
from squid_ui.planning.interaction_handlers import ChooseChoice
from squid_ui.planning.offers.choices import choice_select
from squid_ui.planning.pagination.navigation import NavFactory, default_nav
from squid_ui.planning.realizations import (
    ActionsRealization,
    ControlRealization,
    Realization,
    TextRealization,
    TextSequenceRealization,
)
from squid_ui.planning.semantic_index import UnsupportedSemanticError
from squid_ui.routing import RouteRef
from squid_ui.target_types import Capability

_FORM_CAPABILITIES = frozenset({Capability.FORMS_MODAL, Capability.FORMS_INLINE})


@dataclass(frozen=True, slots=True)
class _PaginationContent:
    factory: NavFactory | None
    footer: Callable[[LayoutContext], TextLike] | None
    page_footer: Callable[[int, int], TextLike] | None = None
    continuation: NavFactory | None = None

    def __call__(self, ctx: LayoutContext) -> DocumentLike[Any, Any]:
        region = ctx.region()
        navigation = region.navigation
        if self.continuation is not None and navigation is not None:
            return cast(tuple[sem.LayoutNode[Any, Any], ...], tuple(navigation.render(self.continuation)))
        if navigation is None or not (navigation.has_previous or navigation.has_next):
            return ()
        selection = region.selection.require()
        total = region.page_count
        controls = navigation.render(self.factory) if self.factory is not None else ()
        # A step-only or static view still needs a readable position.
        has_indicator = navigation.shows_position(controls)
        label = None
        if self.footer is not None:
            label = self.footer(ctx)
        elif (
            not has_indicator
            and selection is not None
            and isinstance(selection.number, Known)
            and isinstance(total, Known)
        ):
            label = (self.page_footer or navigation.chrome.page_footer)(selection.number.value, total.value)
        footer = (sem.Paragraph(label, key="footer"),) if label is not None else ()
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
            if not self.disabled_controls and (
                controls.unavailable_command(node)
                or (isinstance(node, sem.Choices | sem.RoutedChoices) and not node.available)
            ):
                continue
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
    controls: NavFactory | None = None,
    continuation: NavFactory | None = None,
) -> ContextualChrome[R, Realization]:
    """Navigation chrome for a paged region. `page_footer` replaces the chrome's "Page n of m"."""
    factory = controls or context.navigation or (default_nav if default_controls or not context.mounted else None)
    return ContextualChrome(
        contextual(_PaginationContent(factory, footer, page_footer, continuation), key="@pagination"),
        _PaginationRealization(occurrence, disabled_controls),
        counts_only=footer is None and continuation is None,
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
        payload = TextRealization(Text(node.content).document(context.localization).nodes)
    elif isinstance(node, sem.Actions | sem.ActionRow):
        payload = ActionsRealization(navigation=True)
        children = tuple(
            navigation_candidate(
                child, replace(occurrence, identity=OccurrenceId((*occurrence.identity.path, str(index)))), context
            )
            for index, child in enumerate(node.controls if isinstance(node, sem.ActionRow) else node.items)
            if (disabled_controls or not controls.unavailable_command(child))
            and (not isinstance(child, sem.FormTrigger) or _FORM_CAPABILITIES.intersection(context.capabilities))
        )
    elif isinstance(node, sem.Action | sem.RoutedAction):
        press = node.destination if isinstance(node, sem.Action) else RouteRef(node.route_id)
        label = Text(node.label).document(context.localization).plain()
        payload = ControlRealization(
            label,
            controls.Action(node.key, press.policy.mode) if isinstance(press, sem.Press) else press,
            style=controls.button_style(node.tone, node.emphasis),
            disabled=not node.available,
            emoji=node.emoji,
        )
        if isinstance(press, sem.Press):
            binding = action_binding(node.key, node.label, press)
    elif isinstance(node, sem.FormTrigger):
        binding, form = form_binding(node.key, node, context.capabilities)
        payload = ControlRealization(
            Text(node.label).document(context.localization).plain(),
            controls.Action(node.key, node.mode),
            style=controls.button_style(node.tone, node.emphasis),
            disabled=not node.available,
            emoji=node.emoji,
        )
    elif isinstance(node, sem.Choices | sem.RoutedChoices):
        menu, binding = choice_select(node, node.key, context, navigation=True, reference=occurrence.reference)
        if not menu.node.options and menu.summaries:
            payload = TextSequenceRealization(menu.summaries)
            binding = None
        else:
            payload = menu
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
    if occurrence.origin is None and isinstance(
        occurrence.graph.units[occurrence.reference].value, sem.Navigation | sem.Items | sem.Choices
    ):
        sources = frozenset({occurrence.reference})
    else:
        sources = occurrence.sources
    if consume is not None:
        consume(len(sources))
    if len(sources) == 1 and occurrence.origin is None:
        source = next(iter(sources))
        unit = occurrence.graph.units[source]
        name = unit.control_name
        if name is not None and not name.startswith(("@", "composition.")) and occurrence.graph.name_counts[name] == 1:
            return name
        value = unit.value
        match value:
            case sem.Action(destination=sem.Press(handler=ChooseChoice(owner=owner, key=key))):
                # Rows describe layout. Moving a choice keeps its owner and option key.
                return _control_id([(*owner, "@choice", key)])
            case _:
                pass
        return _control_id([source.keys])
    return grouped_control_key(occurrence)


def grouped_control_key[RenderTargetT](occurrence: SemanticOccurrence[RenderTargetT]) -> str:
    """Identify a grouped control from its complete semantic source scope."""
    return _control_id(sorted(ref.keys for ref in occurrence.sources))


def _control_id(paths: list[tuple[str, ...]]) -> str:
    encoded = json.dumps(paths, ensure_ascii=True)
    return "composition." + sha256(encoded.encode()).hexdigest()[:32]
