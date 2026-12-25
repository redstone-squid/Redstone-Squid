"""Discover and cache fixed text-and-action sections."""

from dataclasses import dataclass, replace

from squid_ui.authoring import semantic as sem
from squid_ui.content.text import Markup, Text, TextLike
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.composition.constraints import button_violations
from squid_ui.ext.discord.planning.composition.projection import (
    discord_text,
    escape_text,
    resolve_button,
)
from squid_ui.ext.discord.planning.policy import DiscordOfferPolicy
from squid_ui.planning import controls
from squid_ui.planning.composition import (
    DiscoveryCompletion,
    OccurrenceId,
    OfferDiscovery,
    PlanningContext,
    RealizationOffer,
    SemanticOccurrence,
)
from squid_ui.planning.control_bindings import action_binding
from squid_ui.planning.offers.content import paragraph_offers
from squid_ui.planning.offers.interactions import action_display
from squid_ui.planning.offers.navigation import control_key
from squid_ui.planning.offers.policy import OfferScope
from squid_ui.planning.realizations import (
    ClusterRealization,
    ControlRealization,
    Realization,
    RowRealization,
    TextRealization,
)
from squid_ui.planning.resources import EMPTY_COST, ResourceCost
from squid_ui.target_types import Axis

COMPONENT_COSTS = (EMPTY_COST, *(ResourceCost({Axis.COMPONENTS: count}) for count in range(1, 4)))


@dataclass(frozen=True, slots=True)
class PreparedSection(ClusterRealization):
    """The callback-free display and text cost of a keyed paragraph and button."""

    section: scene.Section
    label: TextRealization
    control: ControlRealization
    text_cost: ResourceCost

    @classmethod
    def discover(
        cls,
        scope: OfferScope,
        paragraph_node: sem.Paragraph,
        action_node: sem.Action,
        button_id: OccurrenceId,
        key: str,
        limits: V2Limits,
        previous: PreparedSection | None,
    ) -> PreparedSection | None:
        paragraph = OfferDiscovery.of(paragraph_offers(scope, paragraph_node))
        if len(paragraph.offers) != 1 or paragraph.completion != DiscoveryCompletion.COMPLETE:
            return None
        (text_offer,) = paragraph.offers
        label = text_offer.payload
        if text_offer.fragments or text_offer.effects or text_offer.rejections or type(label) is not TextRealization:
            return None
        control = action_display(key, action_node, Text(action_node.label).document(scope.context.localization).plain())
        button = resolve_button(control)
        if (
            limits.section_texts < 1
            or button_violations(button, limits.components, button_id)
            or not (content := discord_text(label, scope.context.escape_text))
        ):
            return None
        if (
            previous is not None
            and previous.section.texts[0].content == content
            and previous.label == label
            and previous.control == control
        ):
            return previous
        section = scene.Section((scene.Text(content, Markup.DISCORD_MARKDOWN),), button)
        return cls(section, label, control, ResourceCost({Axis.COMPONENTS: 1, Axis.DISPLAY_TEXT: len(content)}))


@dataclass(frozen=True, slots=True)
class _CachedSection:
    prepared: PreparedSection
    content: TextLike | None
    caption: TextLike | None
    environment: tuple[object, ...]

    @staticmethod
    def source(value: TextLike) -> TextLike | None:
        if type(value) is str or (type(value) is Text and value.has_comparable_bindings()):
            return value
        return None

    def matches(self, content: TextLike, caption: TextLike, environment: tuple[object, ...]) -> bool:
        return (
            self.content is not None
            and self.caption is not None
            and self.environment == environment
            and (self.content is content or self.content == self.source(content))
            and (self.caption is caption or self.caption == self.source(caption))
        )


def action_section_offers[RenderTargetT](
    limits: V2Limits,
    policy: DiscordOfferPolicy,
    occurrence: SemanticOccurrence[RenderTargetT],
    context: PlanningContext,
) -> OfferDiscovery[RenderTargetT, Realization] | None:
    """Prepare the fixed containers together, retaining the ordinary text and action domains."""

    def children(parent: SemanticOccurrence[RenderTargetT]) -> tuple[SemanticOccurrence[RenderTargetT], ...]:
        refs = parent.graph.children[parent.reference]
        context.work.consume(len(refs))
        return tuple(
            replace(
                parent,
                reference=ref,
                identity=OccurrenceId((*parent.identity.path, ref.keys[-1])),
                palette=context.palette,
            )
            for ref in refs
        )

    graph = occurrence.graph
    match graph.children.get(occurrence.reference, ()):
        case (text_ref, row_ref):
            paragraph_node = graph.units[text_ref].value
            row_node = graph.units[row_ref].value
        case _:
            return None
    if not isinstance(paragraph_node, sem.Paragraph) or not isinstance(row_node, sem.ActionRow):
        return None
    match row_node.controls:
        case (sem.Action(destination=sem.Press() as press) as action_node,):
            pass
        case _:
            return None
    text, row = children(occurrence)
    (button,) = children(row)
    scope = OfferScope(text, context, policy)
    if scope.keep is not None and scope.text_capacity is not None:
        return None
    key = control_key(button, consume=context.work.consume)
    cache = context.prepared_fragments
    path = occurrence.reference.keys
    entry = cache.get(_CachedSection, path) if cache is not None else None
    environment = (
        context.localization,
        scope.text_capacity,
        limits,
        context.escape_text is escape_text,
        key,
        press.policy.mode,
        controls.button_style(action_node.tone, action_node.emphasis),
        action_node.available,
        action_node.emoji,
    )
    standard_escape = context.escape_text is None or context.escape_text is escape_text
    if entry is not None and standard_escape and entry.matches(paragraph_node.content, action_node.label, environment):
        prepared = entry.prepared
    else:
        prepared = PreparedSection.discover(
            scope, paragraph_node, action_node, button.identity, key, limits, entry.prepared if entry else None
        )
        if prepared is None:
            return None
        if cache is not None:
            cache.put(
                path,
                _CachedSection(
                    prepared,
                    _CachedSection.source(paragraph_node.content) if standard_escape else None,
                    _CachedSection.source(action_node.label) if standard_escape else None,
                    environment,
                ),
            )

    text_choice = RealizationOffer[RenderTargetT, Realization](
        text, "text", prepared.label, minimum_cost=COMPONENT_COSTS[1]
    )
    button_choice = RealizationOffer[RenderTargetT, Realization](
        button,
        "button",
        prepared.control,
        interaction=True,
        binding=action_binding(key, action_node.label, press),
        minimum_cost=COMPONENT_COSTS[1],
    )
    row_offer = RealizationOffer[RenderTargetT, Realization](
        row, "container", RowRealization(), (button,), minimum_cost=COMPONENT_COSTS[1]
    )
    cluster = RealizationOffer[RenderTargetT, Realization](
        occurrence, "container", prepared, (text, row), flow=True, minimum_cost=EMPTY_COST
    )
    return OfferDiscovery(
        (cluster,),
        fixed_descendants=(text_choice, row_offer, button_choice),
    )
