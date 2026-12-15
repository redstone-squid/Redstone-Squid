"""Opaque widgets participate only through declared, independently checked contracts."""

from dataclasses import dataclass, field
from typing import override

import pytest

import squid_ui as ui
from squid_i18n import tree
from squid_ui.authoring.presentations import AtomicNode
from squid_ui.content.assets import Asset
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.composition.v2 import V2CompositionRules
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import ComponentsV2Target, DiscordAdapter
from squid_ui.planning import (
    AutomaticComposition,
    FixedComposition,
)
from squid_ui.planning.composition import (
    AtomicContract,
    CandidateComposition,
    CertificateScope,
    Evaluation,
    OfferDiscovery,
    Placement,
    PlanningContext,
    RealizationOffer,
    ResourceIdentity,
    SemanticOccurrence,
)
from squid_ui.planning.realizations import DownloadRealization, Realization, TextRealization
from squid_ui.planning.resources import ResourceCost
from squid_ui.planning.target import AdapterProfile
from squid_ui.target_types import Axis
from tests.support.planning import retained_allocation

TARGET = components_v2_target(AdapterProfile(DiscordAdapter, "composition.atoms", ">=1"))


@dataclass(frozen=True, slots=True)
class Badge(AtomicNode):
    label: str


@dataclass(frozen=True, slots=True)
class FileBadge(AtomicNode):
    asset: Asset


@dataclass(frozen=True, slots=True)
class BadgeRules(V2CompositionRules[ComponentsV2Target]):
    cost_error: int = 0
    requires: frozenset[str] = frozenset()
    placements: frozenset[Placement] = frozenset(Placement)
    calls: list[str] = field(default_factory=list, compare=False)

    @override
    def offers(
        self, occurrence: SemanticOccurrence[ComponentsV2Target], context: PlanningContext
    ) -> OfferDiscovery[ComponentsV2Target, Realization]:
        value = occurrence.graph.units[occurrence.reference].value
        if isinstance(value, Badge):
            context.work.consume()
            return OfferDiscovery.of(
                (
                    RealizationOffer(
                        occurrence,
                        "badge",
                        TextRealization((tree.literal(value.label),)),
                        effects=occurrence.scope_effects(value.effects),
                        atomic=AtomicContract(
                            ResourceCost(
                                {
                                    Axis.DISPLAY_TEXT: len(value.label) + self.cost_error,
                                    Axis.COMPONENTS: int(bool(value.label)),
                                }
                            ),
                            capabilities=self.requires,
                            placements=self.placements,
                        ),
                    ),
                )
            )
        if isinstance(value, FileBadge):
            context.work.consume()
            return OfferDiscovery.of(
                (
                    RealizationOffer(
                        occurrence,
                        "file-badge",
                        DownloadRealization(value.asset, (), (), spoiler=False),
                        effects=occurrence.scope_effects(value.effects),
                        atomic=AtomicContract(
                            ResourceCost({Axis.COMPONENTS: 1}),
                            {ResourceIdentity("attachment", value.asset.key): ResourceCost({Axis.ATTACHMENTS: 1})},
                        ),
                    ),
                )
            )
        return super().offers(occurrence, context)

    @override
    def evaluate(
        self, candidate: CandidateComposition[ComponentsV2Target, Realization], context: PlanningContext
    ) -> Evaluation[object, discord_scene.ComponentsV2]:
        self.calls.append("prepare")
        return super().evaluate(candidate, context)

    @override
    def build(self, preparation: discord_scene.ComponentsV2, context: PlanningContext) -> discord_scene.ComponentsV2:
        self.calls.append("build")
        return super().build(preparation, context)

    @override
    def validate(
        self,
        body: discord_scene.ComponentsV2,
        expected: Evaluation[object, discord_scene.ComponentsV2],
        context: PlanningContext,
    ) -> None:
        self.calls.append("validate")
        super().validate(body, expected, context)


def test_custom_atomic_rules_use_the_public_composition_boundary() -> None:
    rules = BadgeRules()
    result = ui.planning.plan(Badge("badge", "Ready"), target=TARGET, composition=FixedComposition(rules))
    assert result.scene.body.children == (discord_scene.Text("Ready", ui.text.Markup.DISCORD_MARKDOWN),)
    assert rules.calls == ["prepare", "build", "validate"]


def test_atomic_declared_cost_must_match_evaluation() -> None:
    rules = BadgeRules(cost_error=1)
    with pytest.raises(DrawInvariantError, match="atomic evaluation"):
        ui.planning.plan(Badge("badge", "Ready"), target=TARGET, composition=FixedComposition(rules))
    assert rules.calls == ["prepare"]


def test_atomic_shared_resources_deduplicate_and_obey_enclosing_budgets() -> None:
    asset = ui.file(b"data", filename="report.txt")
    content = ui.stack(FileBadge("one", asset), FileBadge("two", asset)).budget(limits={Axis.ATTACHMENTS: 1})
    result = ui.planning.plan(content, target=TARGET, composition=FixedComposition(BadgeRules()))
    assert result.cost.get(Axis.ATTACHMENTS) == 1
    assert result.cost.get(Axis.COMPONENTS) == 2
    assert result.asset(asset.key) is asset


def test_composition_search_can_split_atoms_across_pages() -> None:
    content = ui.paginated(Badge("first", "a" * 2500), Badge("second", "b" * 2500), key="badges", title="Badges")
    result = ui.planning.plan(content, target=TARGET, composition=AutomaticComposition(BadgeRules()))

    assert result.certificate is CertificateScope.FAMILY
    (region,) = retained_allocation(result).regions.values()
    assert region.cuts == (1, 2)
