"""Build region navigation and stable identities for composed controls."""

from dataclasses import replace
from typing import Any

from squid_i18n import tree
from squid_ui.content.text import Text, TextLike
from squid_ui.ext.discord.planning.realizations import PremiumRealization
from squid_ui.ext.discord.primitives import nodes as primitive
from squid_ui.interactions import ActionBinding
from squid_ui.interactions.forms import FormBinding
from squid_ui.paths import Position
from squid_ui.planning import controls
from squid_ui.planning.composition import (
    CandidateComposition,
    OccurrenceId,
    PlanningContext,
    RealizationOffer,
    SemanticOccurrence,
)
from squid_ui.planning.offers.navigation import navigation_id
from squid_ui.planning.realizations import (
    ControlRealization,
    EntityRealization,
    Realization,
    RowRealization,
    SelectRealization,
)
from squid_ui.planning.semantic_index import UnsupportedSemanticError
from squid_ui.routing import RouteRef


def navigation_candidate[RenderTargetT](
    node: primitive.Node[Any],
    occurrence: SemanticOccurrence[RenderTargetT],
    context: PlanningContext,
) -> CandidateComposition[RenderTargetT, Realization]:
    """Expose navigation structure and bindings before its resource certification."""
    context.work.consume()

    def label(value: TextLike | None) -> str | None:
        return (
            None if value is None else "".join(tree.plain(n) for n in Text(value).document(context.localization).nodes)
        )

    if isinstance(node, primitive.Button | primitive.SelectMenu | primitive.EntitySelect):
        node = replace(node, key=navigation_id(node.key, occurrence, context))
    binding = None
    form: FormBinding[Any] | None = None
    children: tuple[CandidateComposition[RenderTargetT, Realization], ...] = ()
    payload: Realization
    match node:
        case primitive.Row(items=items):
            payload = RowRealization()
            children = tuple(
                navigation_candidate(
                    child,
                    replace(occurrence, identity=OccurrenceId((*occurrence.identity.path, Position("part", index)))),
                    context,
                )
                for index, child in enumerate(items)
            )
        case primitive.Button():
            payload = ControlRealization(
                label(node.label) or "",
                controls.Action(node.key, node.mode),
                style=node.style,
                disabled=node.disabled,
                emoji=node.emoji,
            )
            binding = ActionBinding(
                node.key,
                node.on_click,
                node.mode,
                guard=node.guard,
                busy=node.busy,
                label=node.label or (node.emoji.name if node.emoji is not None else ""),
                record=node.record,
            )
            if isinstance(node, primitive.FormButton):
                form = node.form
        case primitive.RoutedButton():
            payload = ControlRealization(
                label(node.label) or "",
                RouteRef(node.route_id),
                style=node.style,
                disabled=node.disabled,
                emoji=node.emoji,
            )
        case primitive.PremiumButton():
            payload = PremiumRealization(node.sku_id)
        case primitive.LinkButton():
            payload = ControlRealization(
                label(node.label) or "", controls.Url(node.url), disabled=node.disabled, emoji=node.emoji
            )
        case primitive.SelectMenu() | primitive.RoutedSelect():
            options = tuple(
                controls.Option(
                    label(option.label) or "",
                    option.value,
                    label(option.description),
                    option.default,
                    option.emoji,
                )
                for option in node.options
            )
            if isinstance(node, primitive.SelectMenu):
                payload = SelectRealization(
                    controls.Select(
                        options,
                        controls.Action(node.key, node.mode),
                        label(node.placeholder),
                        node.min_values,
                        node.max_values,
                        node.disabled,
                    )
                )
                binding = ActionBinding(node.key, node.on_select, node.mode, routes=node.routes)
            else:
                payload = SelectRealization(
                    controls.Select(
                        options,
                        RouteRef(node.route_id),
                        label(node.placeholder),
                        node.min_values,
                        node.max_values,
                        node.disabled,
                    )
                )
        case primitive.EntitySelect():
            payload = EntityRealization(
                controls.EntitySelect(
                    node.entity_type,
                    node.key,
                    label(node.placeholder),
                    node.default_values,
                    node.conversation_types,
                    node.min_values,
                    node.max_values,
                    node.disabled,
                    node.mode,
                )
            )
            binding = ActionBinding(node.key, node.on_select, node.mode)
        case _:
            msg = f"navigation {type(node).__name__}"
            raise UnsupportedSemanticError(msg)
    return CandidateComposition(
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "navigation",
            payload,
            tuple(child.offer.occurrence for child in children),
            binding=binding,
            form=form,
        ),
        children,
    )
