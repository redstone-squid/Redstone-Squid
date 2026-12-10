"""Opaque widgets participate only through declared, independently checked contracts."""

from dataclasses import dataclass, field, replace
from typing import override

import pytest

import squid_ui as sl
from squid_i18n import tree
from squid_ui.authoring.presentations import AtomicNode
from squid_ui.content.assets import Asset
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.composition_v2 import V2CompositionRules
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import ComponentsV2Target, DiscordAdapter
from squid_ui.planning import (
    AutomaticComposition,
    CompositionInfeasibleError,
    CompositionRejectedError,
    FixedComposition,
)
from squid_ui.planning.composition import (
    AtomicContract,
    CandidateComposition,
    CapacityExceeded,
    CertificateScope,
    Evaluation,
    OfferDiscovery,
    Placement,
    PlanningContext,
    RealizationOffer,
    ResourceIdentity,
    SemanticOccurrence,
    SharedResources,
    SharedUse,
    UnsupportedCapability,
)
from squid_ui.planning.errors import CompositionUnsupportedError
from squid_ui.planning.realizations import DownloadRealization, Realization, TextRealization
from squid_ui.planning.resources import EMPTY_COST, ResourceCost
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
    result = sl.planning.plan(Badge("badge", "Ready"), target=TARGET, composition=FixedComposition(rules))
    assert result.scene.body.children == (discord_scene.Text("Ready", sl.text.Markup.DISCORD_MARKDOWN),)
    assert rules.calls == ["prepare", "build", "validate"]


def test_delivery_resources_keep_their_kind_when_keys_overlap() -> None:
    palette = ResourceIdentity("palette", "default")
    font = ResourceIdentity("font", "default")

    class ResourceRules(BadgeRules):
        @override
        def evaluate(
            self, candidate: CandidateComposition[ComponentsV2Target, Realization], context: PlanningContext
        ) -> Evaluation[object, discord_scene.ComponentsV2]:
            result = super().evaluate(candidate, context)
            return replace(
                result,
                resources=SharedResources.combine(
                    (SharedUse(palette, "blue", EMPTY_COST), SharedUse(font, "mono", EMPTY_COST))
                ),
            )

    result = sl.planning.plan(sl.paragraph("Ready"), target=TARGET, composition=FixedComposition(ResourceRules()))
    assert result.resources == {palette: "blue", font: "mono"}
    assert result.asset("default") is None
    assert result.scene.assets == ()


def test_atomic_declared_cost_must_match_evaluation() -> None:
    rules = BadgeRules(cost_error=1)
    with pytest.raises(DrawInvariantError, match="atomic evaluation"):
        sl.planning.plan(Badge("badge", "Ready"), target=TARGET, composition=FixedComposition(rules))
    assert rules.calls == ["prepare"]


def test_atomic_capabilities_are_checked_before_preparing_output() -> None:
    rules = BadgeRules(requires=frozenset({"test.missing"}))
    with pytest.raises(CompositionRejectedError):
        sl.planning.plan(Badge("badge", "Ready"), target=TARGET, composition=FixedComposition(rules))
    assert rules.calls == []


def test_atomic_placement_constraints_apply_to_repeated_chrome() -> None:
    rules = BadgeRules(placements=frozenset({Placement.CONTENT}))
    region = sl.paginated(sl.paragraph("Body"), key="region", title="Region", header=(Badge("badge", "Header"),))
    with pytest.raises(CompositionRejectedError):
        sl.planning.plan(region, target=TARGET, composition=FixedComposition(rules))
    assert rules.calls == []


def test_atomic_shared_resources_deduplicate_and_obey_enclosing_budgets() -> None:
    asset = sl.file(b"data", filename="report.txt")
    content = sl.stack(FileBadge("one", asset), FileBadge("two", asset)).budget(limits={Axis.ATTACHMENTS: 1})
    result = sl.planning.plan(content, target=TARGET, composition=FixedComposition(BadgeRules()))
    assert result.cost.get(Axis.ATTACHMENTS) == 1
    assert result.cost.get(Axis.COMPONENTS) == 2
    assert result.asset(asset.key) is asset


def test_composition_search_rejects_atomic_capabilities_during_discovery() -> None:
    rules = BadgeRules(requires=frozenset({"test.missing"}))
    with pytest.raises(CompositionUnsupportedError) as caught:
        sl.planning.plan(Badge("badge", "Ready"), target=TARGET, composition=AutomaticComposition(rules))

    assert rules.calls == []
    assert any(isinstance(violation, UnsupportedCapability) for violation in caught.value.diagnostics.violations)


def test_composition_search_rejects_the_cost_of_atoms_that_must_coexist() -> None:
    rules = BadgeRules()
    content = sl.stack(*(Badge(f"badge-{index}", "Ready") for index in range(41)))
    with pytest.raises(CompositionInfeasibleError) as caught:
        sl.planning.plan(content, target=TARGET, composition=AutomaticComposition(rules))

    assert rules.calls == []
    assert any(
        isinstance(violation, CapacityExceeded)
        and (violation.axis, violation.used, violation.capacity) == (Axis.COMPONENTS, 41, 40)
        for violation in caught.value.diagnostics.violations
    )


def test_composition_search_can_split_atoms_across_pages() -> None:
    content = sl.paginated(Badge("first", "a" * 2500), Badge("second", "b" * 2500), key="badges", title="Badges")
    result = sl.planning.plan(content, target=TARGET, composition=AutomaticComposition(BadgeRules()))

    assert result.certificate is CertificateScope.FAMILY
    (region,) = retained_allocation(result).regions.values()
    assert region.cuts == (1, 2)


def test_composition_search_counts_shared_atomic_cost_once() -> None:
    asset = sl.file(b"data", filename="report.txt")
    content = sl.stack(FileBadge("one", asset), FileBadge("two", asset))
    target = TARGET.reserve(ResourceCost({Axis.ATTACHMENTS: TARGET.limits.attachments - 1}))
    result = sl.planning.plan(
        content, target=target, composition=AutomaticComposition(BadgeRules(limits=target.limits))
    )

    assert result.cost.get(Axis.ATTACHMENTS) == 1


def test_builtin_rules_do_not_guess_an_opaque_widgets_meaning() -> None:
    with pytest.raises(CompositionRejectedError):
        sl.planning.plan(Badge("badge", "Ready"), target=TARGET, composition=sl.planning.CompositionOptions())


def test_atomic_effects_remain_scoped_and_require_non_strict_admission() -> None:
    node = Badge("badge", "", effects=(sl.presentations.omit("badge"),))
    with pytest.raises(CompositionRejectedError):
        sl.planning.plan(node, target=TARGET, composition=FixedComposition(BadgeRules()), strict=True)
    result = sl.planning.plan(node, target=TARGET, composition=FixedComposition(BadgeRules()), strict=False)
    assert not result.scene.body.children
    assert not result.lossless
    assert result.effects == (sl.presentations.omit(sl.presentations.ref("@document", "badge")),)
    assert any(event.code == "composition.effect" and event.path == "@document/badge" for event in result.report.events)
