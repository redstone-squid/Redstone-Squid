"""Discord classic composition rules."""

from dataclasses import asdict, dataclass

from squid_ui.content.assets import Asset
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.limits import ClassicLimits
from squid_ui.ext.discord.planning.composition.classic.evaluation import ClassicEvaluation
from squid_ui.ext.discord.planning.composition.classic.validation import validate_scene
from squid_ui.ext.discord.planning.composition.constraints import constrain_offers
from squid_ui.ext.discord.planning.policy import DiscordOfferPolicy
from squid_ui.planning.composition import (
    CandidateComposition,
    Evaluation,
    OfferDiscovery,
    PlanningContext,
    SemanticOccurrence,
)
from squid_ui.planning.offers import semantic_offers
from squid_ui.planning.realizations import (
    Realization,
    TableForm,
)
from squid_ui.planning.separable_regions import regions_are_separable


@dataclass(frozen=True, slots=True)
class ClassicCompositionRules[RenderTargetT]:
    limits: ClassicLimits = ClassicLimits()

    def offers(
        self, occurrence: SemanticOccurrence[RenderTargetT], context: PlanningContext
    ) -> OfferDiscovery[RenderTargetT, Realization]:
        offers = semantic_offers(
            occurrence,
            context,
            DiscordOfferPolicy(
                table_forms=(TableForm.RECORDS, TableForm.MATRIX),
                panels=True,
                nested_panels=False,
                text_limit=min(self.limits.content, self.limits.embeds.description),
                native_controls=True,
                panel_text_limit=self.limits.embeds.description,
                row_controls=self.limits.components.row_buttons,
                select_options_per_page=self.limits.components.select_options or None,
                embed_limits=asdict(self.limits.embeds),
            ),
        )

        return OfferDiscovery.of(constrain_offers(offers, context, self.limits.components))

    def evaluate(
        self, candidate: CandidateComposition[RenderTargetT, Realization], context: PlanningContext
    ) -> Evaluation[Asset, scene.ClassicMessage]:
        return ClassicEvaluation[RenderTargetT](self.limits, candidate, context).evaluate()

    def separates_regions(self, root: CandidateComposition[RenderTargetT, Realization]) -> bool:
        return regions_are_separable(root, panels_have_limits=True)

    def build(self, preparation: scene.ClassicMessage, context: PlanningContext) -> scene.ClassicMessage:
        context.work.consume()
        return preparation

    def validate(
        self, body: scene.ClassicMessage, expected: Evaluation[Asset, scene.ClassicMessage], context: PlanningContext
    ) -> None:
        validate_scene(self.limits, body, expected, context)
