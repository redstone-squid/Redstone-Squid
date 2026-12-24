"""Components V2 offer discovery and composition rules."""

from dataclasses import dataclass, replace
from itertools import accumulate
from typing import Any

from squid_ui.authoring import adaptations
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import Alternatives, TextPresentation
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.composition.constraints import constrain_offers
from squid_ui.ext.discord.planning.composition.projection import (
    ANSI_FENCE_CHARS,
    ansi_offsets,
    discord_rows,
    discord_text,
)
from squid_ui.ext.discord.planning.composition.v2.evaluation import CandidateEvaluator
from squid_ui.ext.discord.planning.composition.v2.sections import COMPONENT_COSTS, action_section_offers
from squid_ui.ext.discord.planning.composition.v2.validation import validate_scene
from squid_ui.ext.discord.planning.native_offers import gallery_offers
from squid_ui.ext.discord.planning.policy import DiscordOfferPolicy
from squid_ui.ext.discord.planning.realizations import (
    CollapsibleItemRealization,
    CollapsibleRealization,
    FileRealization,
    NativeSectionRealization,
    OverflowRealization,
    PremiumRealization,
    SeparatorRealization,
    ThumbnailRealization,
)
from squid_ui.ext.discord.primitives import nodes as primitive
from squid_ui.interactions.ownership import Uncontrolled
from squid_ui.planning.composition import (
    CandidateComposition,
    CapacityExceeded,
    Evaluation,
    OfferDiscovery,
    PageWeights,
    PlanningContext,
    RealizationOffer,
    SemanticOccurrence,
)
from squid_ui.planning.offers import semantic_offers
from squid_ui.planning.realizations import (
    ActionsRealization,
    ControlRealization,
    DividerRealization,
    DownloadRealization,
    EntityRealization,
    FlowRealization,
    ImageRealization,
    PanelRealization,
    Realization,
    RowRealization,
    SelectRealization,
    TableForm,
    TextRealization,
    TextSequenceRealization,
)
from squid_ui.planning.resources import ResourceCost
from squid_ui.planning.semantic_index import StructuralGroup
from squid_ui.planning.separable_regions import regions_are_separable
from squid_ui.target_types import Axis


def _unpaged_ceiling(occurrence: SemanticOccurrence[Any]) -> int | None:
    """The character budget this text must meet as a whole, or None if a pager might split it."""
    ceiling: int | None = None
    for ancestor in occurrence.ancestors():
        match ancestor:
            case adaptations.Paged() | sem.Paginated():
                return None
            case adaptations.Budgeted(characters=adaptations.CharacterBudget() as characters):
                ceiling = characters.ceiling if ceiling is None else min(ceiling, characters.ceiling)
            case (
                adaptations.Wrapper()
                | sem.Document()
                | sem.Group()
                | sem.Stack()
                | sem.Section()
                | sem.Article()
                | sem.Aside()
            ):
                pass
            case _:
                return None
    return ceiling


@dataclass(frozen=True, slots=True)
class V2CompositionRules[RenderTargetT]:
    limits: V2Limits = V2Limits()

    @property
    def policy(self) -> DiscordOfferPolicy:
        return DiscordOfferPolicy(
            table_forms=(TableForm.RECORDS, TableForm.MATRIX),
            panels=True,
            nested_panels=False,
            character_budgets=True,
            code_fence_chars=len("```\n\n```"),
            native_controls=True,
            native_v2=True,
            row_controls=self.limits.components.row_buttons,
            select_options_per_page=self.limits.components.select_options or None,
            overflow_items=self.limits.overflow_items,
        )

    def text_flow_cost(
        self, offer: RealizationOffer[RenderTargetT, Realization], context: PlanningContext
    ) -> tuple[int, int] | None:
        # A custom evaluator can change both placement rules and the meaning of a cost.
        if type(self) is not V2CompositionRules or context.assets or context.capacities != self.limits.capacities:
            return None
        value = offer.occurrence.graph.units[offer.occurrence.reference].value
        if isinstance(value, sem.Group | sem.Stack | Alternatives) and type(offer.payload) is FlowRealization:
            return (0, 0)
        if (
            isinstance(value, sem.Paragraph | sem.Heading | sem.Note | TextPresentation)
            and type(offer.payload) is TextRealization
        ):
            rendered = discord_text(offer.payload, context.escape_text)
            return (len(rendered), int(bool(rendered)))
        return None

    def separates_regions(self, root: CandidateComposition[RenderTargetT, Realization]) -> bool:
        return regions_are_separable(root)

    def independent_page_parts(
        self, root: CandidateComposition[RenderTargetT, Realization], context: PlanningContext
    ) -> tuple[CandidateComposition[RenderTargetT, Realization], ...] | None:
        """Split a flow root into top-level text and uncontrolled pagers.

        Transparent groups around them flatten away. Each part's V2 components and
        characters then add up, so the joined message needs no further checks.
        """
        if (
            context.assets
            or context.capacities != self.limits.capacities
            or type(root.offer.payload) is not FlowRealization
        ):
            return None

        parts: list[CandidateComposition[RenderTargetT, Realization]] = []
        pending = [(child, True) for child in reversed(root.children)]
        while pending:
            context.work.consume()
            part, top_level = pending.pop()
            offer = part.offer
            value = offer.occurrence.graph.units[offer.occurrence.reference].value
            if offer.effects or offer.atomic is not None or offer.binding is not None or offer.form is not None:
                return None
            if offer.region is not None:
                if (
                    not top_level
                    or type(value) is not sem.Paginated
                    or not isinstance(offer.region.owner, Uncontrolled)
                ):
                    return None
            elif not isinstance(
                value, sem.Group | sem.Stack | StructuralGroup | sem.Paragraph | sem.Heading | sem.Note
            ):
                return None
            if type(offer.payload) not in (FlowRealization, TextRealization):
                return None
            standalone = offer.region is not None or isinstance(offer.payload, TextRealization)
            if top_level and standalone:
                parts.append(part)
            pending.extend((child, top_level and not standalone) for child in reversed(part.children))

        return tuple(parts)

    def join_independent_pages(self, parts: tuple[scene.ComponentsV2, ...]) -> scene.ComponentsV2:
        return scene.ComponentsV2(tuple(node for part in parts for node in part.children))

    def offers(
        self, occurrence: SemanticOccurrence[RenderTargetT], context: PlanningContext
    ) -> OfferDiscovery[RenderTargetT, Realization]:
        value = occurrence.graph.units[occurrence.reference].value
        if isinstance(value, sem.Cluster) and value.key is not None and occurrence.fragment is None:
            fixed = action_section_offers(self.limits, self.policy, occurrence, context)
            if fixed is not None:
                return fixed
        return self._ordinary_offers(occurrence, context)

    def _ordinary_offers(
        self, occurrence: SemanticOccurrence[RenderTargetT], context: PlanningContext
    ) -> OfferDiscovery[RenderTargetT, Realization]:
        value = occurrence.graph.units[occurrence.reference].value
        if isinstance(value, primitive.Section) and not 1 <= len(value.texts) <= self.limits.section_texts:
            context.work.consume()
            return OfferDiscovery(())
        offers = (
            gallery_offers(occurrence, context, value)
            if (isinstance(value, sem.Media) and value.display is sem.MediaDisplay.COLLECTION and value.items)
            else semantic_offers(
                occurrence,
                context,
                self.policy,
            )
        )

        checked = OfferDiscovery.of(constrain_offers(offers, context, self.limits.components, v2=self.limits))
        bounded = tuple(self._bound_offer(offer, context) for offer in checked.offers)
        if (ceiling := _unpaged_ceiling(occurrence)) is not None:
            bounded = tuple(self._reject_over_budget(offer, ceiling, context) for offer in bounded)
        return replace(checked, offers=bounded)

    def _reject_over_budget(
        self, offer: RealizationOffer[RenderTargetT, Realization], ceiling: int, context: PlanningContext
    ) -> RealizationOffer[RenderTargetT, Realization]:
        """Rule out text that breaks its own budget, before the search divides other pages to fit it."""
        if type(offer.payload) is not TextRealization or offer.region is not None:
            return offer
        used = len(discord_text(offer.payload, context.escape_text))
        if used <= ceiling:
            return offer
        violation = CapacityExceeded(offer.occurrence.identity, Axis.DISPLAY_TEXT, used, ceiling)
        return replace(offer, rejections=(*offer.rejections, violation))

    def _bound_offer(
        self, offer: RealizationOffer[RenderTargetT, Realization], context: PlanningContext
    ) -> RealizationOffer[RenderTargetT, Realization]:
        match offer.payload:
            case NativeSectionRealization():
                accessory = offer.children[-1]
                # A valid section must realize at least one text component.
                # An opaque accessory can declare its own component cost.
                known_accessory = isinstance(
                    accessory.graph.units[accessory.reference].value,
                    primitive.Button
                    | primitive.RoutedButton
                    | primitive.LinkButton
                    | primitive.PremiumButton
                    | primitive.OverflowMenu
                    | primitive.Thumbnail,
                )
                return replace(
                    offer, minimum_cost=COMPONENT_COSTS[1], minimum_subtree_cost=COMPONENT_COSTS[2 + known_accessory]
                )
            case RowRealization() | ControlRealization() | PremiumRealization():
                count = 1
            case (
                ThumbnailRealization()
                | DividerRealization()
                | SeparatorRealization()
                | FileRealization()
                | ImageRealization()
                | DownloadRealization()
                | CollapsibleRealization()
                | OverflowRealization()
            ):
                count = 1
            case SelectRealization() | EntityRealization():
                count = 2
            case PanelRealization(framed=framed, thumbnail=thumbnail):
                count = int(framed) + (2 if thumbnail is not None else 0)
            case ActionsRealization():
                # Direct controls require a row. Count the row once even when
                # several controls can share it.
                count = int(
                    any(
                        isinstance(
                            child.graph.units[child.reference].value,
                            sem.Action
                            | sem.RoutedAction
                            | sem.Link
                            | sem.Toggle
                            | sem.FormTrigger
                            | primitive.Button
                            | primitive.RoutedButton
                            | primitive.LinkButton
                            | primitive.PremiumButton
                            | primitive.OverflowMenu,
                        )
                        for child in offer.children
                    )
                )
            case TextRealization() as payload:
                rendered = discord_text(payload, context.escape_text)
                count = int(bool(rendered))
                if payload.colored and offer.region is not None and (plain := offer.region.weights) is not None:
                    prefix = ansi_offsets(payload.nodes, plain.prefix)
                    weights = PageWeights(Axis.DISPLAY_TEXT, prefix, ANSI_FENCE_CHARS)
                    offer = replace(offer, region=replace(offer.region, weights=weights))
                if payload.role == "code" and offer.region is None:
                    # Outside a region the full block is unavoidable. The search
                    # stops accumulating these bounds at any enclosing pager.
                    return replace(
                        offer, minimum_cost=ResourceCost({Axis.COMPONENTS: count, Axis.DISPLAY_TEXT: len(rendered)})
                    )
            case TextSequenceRealization() as sequence if (
                type(self) is V2CompositionRules
                and offer.region is not None
                and offer.region.weights is None
                and offer.fragments is not None
                and len(offer.fragments.legal_ends) > 1
                and offer.fragments.payload == sequence.fragment
                and not any(item.continuation for item in sequence.items)
            ):
                # A continuation can change the Markdown of its preceding row.
                # Independent rows have additive costs, including one fewer
                # separator than rows on each page.
                context.work.consume(len(sequence.items))
                separator = len(sequence.separator)
                rows = discord_rows(sequence, context.escape_text)
                prefix = tuple(accumulate((len(row) + separator for row in rows), initial=0))
                weights = PageWeights(Axis.DISPLAY_TEXT, prefix, -separator)
                return replace(offer, region=replace(offer.region, weights=weights), minimum_cost=COMPONENT_COSTS[0])
            case FlowRealization() | TextSequenceRealization() | CollapsibleItemRealization():
                count = 0
            case _:
                return offer
        return replace(offer, minimum_cost=COMPONENT_COSTS[count])

    def evaluate(
        self, candidate: CandidateComposition[RenderTargetT, Realization], context: PlanningContext
    ) -> Evaluation[object, scene.ComponentsV2]:
        evaluator: CandidateEvaluator[RenderTargetT] = CandidateEvaluator(self.limits, context)
        return evaluator.evaluate(candidate)

    def build(self, preparation: scene.ComponentsV2, context: PlanningContext) -> scene.ComponentsV2:
        context.work.consume()
        return preparation

    def validate(
        self, body: scene.ComponentsV2, expected: Evaluation[object, scene.ComponentsV2], context: PlanningContext
    ) -> None:
        validate_scene(self.limits, body, expected, context)
