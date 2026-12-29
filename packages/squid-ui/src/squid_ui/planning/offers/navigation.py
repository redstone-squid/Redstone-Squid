"""Build region navigation and stable identities for composed controls."""

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Any, cast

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
from squid_ui.paths import Key, Path, Position, encode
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
from squid_ui.planning.offers.choices import choice_select, readonly_menu
from squid_ui.planning.pagination.navigation import NavFactory, default_nav
from squid_ui.planning.realizations import (
    ActionsRealization,
    ControlRealization,
    Realization,
    TextRealization,
)
from squid_ui.planning.semantic_index import UnsupportedSemanticError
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
    pager: str
    occurrence: SemanticOccurrence[R]
    disabled_controls: bool

    def __call__(
        self, document: Document[R, Any], context: PlanningContext
    ) -> tuple[CandidateComposition[R, Realization], ...]:
        if document.assets or document.key is not None:
            message = "pagination chrome cannot declare document assets or identity"
            raise UnsupportedSemanticError(message)
        context = replace(context, pager=self.pager)
        result: list[CandidateComposition[R, Realization]] = []
        for index, node in enumerate(document.children):
            if not self.disabled_controls and (
                controls.unavailable_command(node) or (isinstance(node, sem.Choices) and not node.available)
            ):
                continue
            identity = OccurrenceId(
                (
                    *self.occurrence.identity.path,
                    Position("navigation"),
                    Position("part", index),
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
    pager: str,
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
    """Navigation chrome for a paged region, whose buttons get IDs that start with `pager`.

    `page_footer` replaces the chrome's "Page n of m".
    """
    factory = controls or context.navigation or (default_nav if default_controls or not context.mounted else None)
    return ContextualChrome(
        contextual(_PaginationContent(factory, footer, page_footer, continuation), key="pagination"),
        _PaginationRealization(pager, occurrence, disabled_controls),
        counts_only=footer is None and continuation is None,
    )


def navigation_id(key: Key | None, occurrence: SemanticOccurrence[Any], context: PlanningContext) -> str:
    """Make the ID of a page button from its key, so that every pager can call its buttons "next"."""
    if key is None:
        return _hashed_id([occurrence.identity.path])
    return str(key) if context.pager is None else f"{context.pager}.{encode(key)}"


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
                child,
                replace(occurrence, identity=OccurrenceId((*occurrence.identity.path, Position("part", index)))),
                context,
            )
            for index, child in enumerate(node.controls if isinstance(node, sem.ActionRow) else node.items)
            if (disabled_controls or not controls.unavailable_command(child))
            and (not isinstance(child, sem.FormTrigger) or _FORM_CAPABILITIES.intersection(context.capabilities))
        )
    elif isinstance(node, sem.Action):
        press = node.destination
        key = navigation_id(node.key, occurrence, context)
        label = Text(node.label).document(context.localization).plain()
        payload = ControlRealization(
            label,
            controls.Action(key, press.policy.mode) if isinstance(press, sem.Press) else press,
            style=controls.button_style(node.tone, node.emphasis),
            disabled=not node.available,
            emoji=node.emoji,
        )
        if isinstance(press, sem.Press):
            binding = action_binding(key, node.label, press)
    elif isinstance(node, sem.FormTrigger):
        key = navigation_id(node.key, occurrence, context)
        binding, form = form_binding(key, node, context.capabilities)
        payload = ControlRealization(
            Text(node.label).document(context.localization).plain(),
            controls.Action(key, node.mode),
            style=controls.button_style(node.tone, node.emphasis),
            disabled=not node.available,
            emoji=node.emoji,
        )
    elif isinstance(node, sem.Choices):
        key = navigation_id(node.key, occurrence, context)
        menu, binding = choice_select(node, key, context, navigation=True, reference=occurrence.reference)
        if (readonly := readonly_menu(menu, occurrence.reference, context)) is not None:
            payload = readonly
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
    name, value = occurrence.unit.name, occurrence.unit.value
    match value:
        case sem.Items():
            return name.id(Position("items")) if item is None else name.id(item, Position("detail"))
        case sem.Navigation():
            return name.id(Position("destinations"))
        case sem.Choices():
            return name.id(Position("choices"))
        case sem.Actions():
            return name.id(Position("actions"))
        case RootRegion() | sem.List():
            return name.id()
        case adaptations.Paged() if not any(
            isinstance(ancestor, sem.Paginated) and not isinstance(ancestor, RootRegion)
            for ancestor in occurrence.ancestors()
        ):
            return name.id()
        case sem.Paginated() | adaptations.Paged():
            pass
        case _:
            message = f"{type(value).__name__} has no cursor"
            raise LayoutInvariantError(message)
    if occurrence.origin is not None:
        return "/".join(("$", *map(encode, occurrence.page_source.keys[1:])))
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
            parts.append(encode(ref.keys[-1]))
        ref = unit.parent
    return "/".join(("$", *reversed(parts)))


def control_key[RenderTargetT](
    occurrence: SemanticOccurrence[RenderTargetT], *, consume: Callable[[int], None] | None = None
) -> str:
    """Resolve an authored control's identity independently of its live callback."""
    if occurrence.origin is None and isinstance(occurrence.unit.value, sem.Navigation | sem.Items | sem.Choices):
        sources = frozenset({occurrence.reference})
    else:
        sources = occurrence.sources
    if consume is not None:
        consume(len(sources))
    if len(sources) == 1 and occurrence.origin is None:
        source = next(iter(sources))
        if (name := occurrence.graph.control_id(source)) is not None:
            return name
        if choice := occurrence.graph.units[source].choice_handler:
            # Rows describe layout. Moving a choice keeps its owner and option key.
            return _hashed_id([(*choice.owner, Position("choice"), choice.key)])
        return _hashed_id([source.keys])
    return grouped_control_key(occurrence)


def grouped_control_key[RenderTargetT](occurrence: SemanticOccurrence[RenderTargetT]) -> str:
    """Identify a grouped control from its complete semantic source scope."""
    return _hashed_id([ref.keys for ref in occurrence.sources])


def _hashed_id(paths: list[Path]) -> str:
    encoded = json.dumps(sorted("/".join(map(encode, path)) for path in paths), ensure_ascii=True)
    return "composition." + sha256(encoded.encode()).hexdigest()[:32]
