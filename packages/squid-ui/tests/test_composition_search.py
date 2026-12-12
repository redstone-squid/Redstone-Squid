from dataclasses import replace
from itertools import product
from pathlib import Path
from unittest.mock import patch

import pytest

import squid_ui as sl
from squid_ui.content.assets import Asset
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.composition.v2 import V2CompositionRules
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.html.composition import HtmlCompositionRules
from squid_ui.ext.slack.composition import SlackCompositionRules
from squid_ui.ext.slack.protocol import SlackComponentLimits, SlackMessageLimits
from squid_ui.ext.slack.scene import SlackMessage
from squid_ui.ext.slack.surfaces import MessageSurface
from squid_ui.planning.allocation_policy import AllocationGoal, RegionPolicy, SearchCompletion, compare_quality
from squid_ui.planning.composition import (
    BuiltComposition,
    FragmentContract,
    OccurrenceId,
    PlanningContext,
    SemanticOccurrence,
    WorkBudget,
)
from squid_ui.planning.errors import CompositionInfeasibleError, CompositionSearchExhaustedError
from squid_ui.planning.search.coordinator import search_composition
from squid_ui.planning.semantic_index import semantic_graph
from squid_ui.planning.target import AdapterProfile
from squid_ui.target_types import Axis, RenderTarget


def occurrence(node: sl.Renderable[RenderTarget, object]) -> SemanticOccurrence[RenderTarget]:
    graph = semantic_graph(node)
    root = next(reference for reference, unit in graph.units.items() if unit.parent is None)
    return SemanticOccurrence(OccurrenceId(("root",)), graph, root)


def finish[R, B, P, C](built: BuiltComposition[R, B, P], context: PlanningContext) -> BuiltComposition[R, B, P]:
    context.work.consume()
    return built


def test_flat_assignment_rejects_a_fragment_offer_that_also_exposes_child_breaks() -> None:
    root = occurrence(sl.paragraph("text"))
    rules = V2CompositionRules[RenderTarget]()
    context = PlanningContext(WorkBudget(1000))
    discovery = rules.offers(root, context)
    (offer,) = discovery.offers
    fragments = FragmentContract((root.sources,), (1,), lambda start, end: offer.payload)
    invalid = replace(discovery, offers=(replace(offer, flow=True, fragments=fragments),))
    with (
        patch.object(V2CompositionRules, "offers", return_value=invalid),
        pytest.raises(LayoutInvariantError, match="leaf fragment contracts cannot also expose child breaks"),
    ):
        search_composition(root, rules, context, finalize=finish)


def test_joint_sibling_pages_are_certified_and_cursor_independent() -> None:
    node = sl.stack(
        *(
            sl.paginated(*(sl.paragraph(text, key=str(i)) for i, text in enumerate(values)), key=key, title=key)
            for key, values in (("left", ("a" * 12, "b" * 12, "c")), ("right", ("d" * 12, "e" * 12, "f")))
        ),
        key="root",
    )
    limits = V2Limits(total_text=47)
    result = search_composition(
        occurrence(node),
        V2CompositionRules[RenderTarget](limits),
        PlanningContext(WorkBudget(100000), capacities=limits.capacities),
        finalize=finish,
    )
    assert result.diagnostics.optimal
    allocation = result.allocation
    left, right = (OccurrenceId(("root", key)) for key in ("left", "right"))
    assert len(allocation.regions[left].cuts) >= 2
    assert len(allocation.regions[right].cuts) >= 2
    for a, b in product(range(len(allocation.regions[left].cuts)), range(len(allocation.regions[right].cuts))):
        built = allocation.select({left: a, right: b})
        assert built.evaluation.cost.within(limits.capacities)
    assert allocation.select({left: 999}) == allocation.select({left: len(allocation.regions[left].cuts) - 1})


def test_native_table_keeps_presentation_across_pages() -> None:
    node = sl.paginated(
        sl.table(
            sl.columns(sl.column("Name", key="name")),
            *(sl.table_row(str(i), key=str(i)) for i in range(4)),
            key="table",
        ),
        key="region",
        title="Region",
    )
    limits = SlackMessageLimits(blocks=4, components=SlackComponentLimits(table_rows=3))
    result = search_composition(
        occurrence(node),
        SlackCompositionRules[RenderTarget, SlackMessage](MessageSurface(limits)),
        PlanningContext(WorkBudget(100000), capacities=limits.capacities),
        finalize=finish,
    )
    assert result.diagnostics.optimal
    assert dict(result.allocation.selection)[OccurrenceId(("root", "table"))] == "table"
    assert len(result.allocation.regions[OccurrenceId(("root",))].cuts) == 2
    assert all(page.output.evaluation.cost.within(limits.capacities) for page in result.allocation.pages)


def test_html_has_no_invented_global_message_budget() -> None:
    node = sl.paginated(*(sl.paragraph("long " * 1000, key=str(i)) for i in range(5)), key="region", title="Region")
    result = search_composition(
        occurrence(node),
        HtmlCompositionRules[RenderTarget](),
        PlanningContext(WorkBudget(10000)),
        finalize=finish,
    )
    assert result.diagnostics.optimal
    assert len(result.allocation.pages) == 1


def test_nested_regions_only_certify_visible_combinations() -> None:
    node = sl.paginated(
        sl.paginated(sl.paragraph("a"), sl.paragraph("b"), key="inner", title="Inner"),
        sl.paragraph("c"),
        key="outer",
        title="Outer",
    )
    outer, inner = OccurrenceId(("root",)), OccurrenceId(("root", "inner"))
    result = search_composition(
        occurrence(node),
        V2CompositionRules[RenderTarget](),
        PlanningContext(WorkBudget(10000)),
        finalize=finish,
        partitions={outer: (1, 2), inner: (1, 2)},
    )
    assert len(result.allocation.pages) == 3
    assert set(dict(page.coordinates).get(inner) for page in result.allocation.pages) == {None, 0, 1}
    assert result.allocation.select({outer: 1, inner: 0}) is result.allocation.select({outer: 1, inner: 1})


def test_shared_resources_are_deduplicated_in_actual_visible_pages(tmp_path: Path) -> None:
    asset = sl.file(tmp_path / "unread.schem")
    node = sl.stack(
        *(sl.paginated(sl.download(asset, key="file"), sl.paragraph("text"), key=key, title=key) for key in ("a", "b")),
        key="root",
    )
    limits = V2Limits(attachments=1)
    result = search_composition(
        occurrence(node),
        V2CompositionRules[RenderTarget](limits),
        PlanningContext(WorkBudget(10000), capacities=limits.capacities),
        finalize=finish,
    )
    assert result.diagnostics.optimal
    assert result.allocation.select().evaluation.cost.get(Axis.ATTACHMENTS) == 1


def test_hard_and_soft_allocation_minimums_are_distinct() -> None:
    node = sl.stack(*(sl.paginated(sl.paragraph("a"), key=key, title=key) for key in ("a", "b")), key="root")
    policies = {
        OccurrenceId(("root", key)): RegionPolicy(goals=(AllocationGoal(Axis.DISPLAY_TEXT, 10),)) for key in ("a", "b")
    }
    limits = V2Limits(total_text=15)
    context = PlanningContext(WorkBudget(10000), capacities=limits.capacities)
    result = search_composition(
        occurrence(node), V2CompositionRules[RenderTarget](limits), context, finalize=finish, policies=policies
    )
    assert result.nondominated[0].minimum_shortfalls == (9, 9)
    hard = {key: replace(value, goals=(replace(value.goals[0], hard=True),)) for key, value in policies.items()}
    with pytest.raises(CompositionInfeasibleError):
        search_composition(
            occurrence(node),
            V2CompositionRules[RenderTarget](limits),
            PlanningContext(WorkBudget(10000), capacities=limits.capacities),
            finalize=finish,
            policies=hard,
        )


def test_empty_region_is_valid_and_impossible_atom_is_infeasible() -> None:
    empty = search_composition(
        occurrence(sl.paginated(key="empty", title="Empty")),
        V2CompositionRules[RenderTarget](),
        PlanningContext(WorkBudget(1000)),
        finalize=finish,
    )
    assert len(empty.allocation.pages) == 1
    with pytest.raises(CompositionInfeasibleError):
        search_composition(
            occurrence(sl.paginated(sl.paragraph("x" * 100), key="r", title="R")),
            V2CompositionRules[RenderTarget](V2Limits(total_text=10)),
            PlanningContext(WorkBudget(10000)),
            finalize=finish,
        )


def test_budget_exhaustion_keeps_only_fully_certified_families() -> None:
    node = sl.paginated(*(sl.paragraph("x" * 10, key=str(i)) for i in range(6)), key="region", title="Region")
    rules = V2CompositionRules[RenderTarget](V2Limits(total_text=35))
    statuses: set[str] = set()
    for budget in (1, 100, 500, 1000, 3000, 10000, 50000):
        try:
            result = search_composition(occurrence(node), rules, PlanningContext(WorkBudget(budget)), finalize=finish)
        except CompositionSearchExhaustedError as error:
            assert error.diagnostics.work_used <= budget
            statuses.add("no_result")
        else:
            statuses.add(result.diagnostics.completion)
            assert result.diagnostics.work_used <= budget
            assert all(page.output.evaluation.cost.within(rules.limits.capacities) for page in result.allocation.pages)
    assert {"no_result", SearchCompletion.EXHAUSTED, SearchCompletion.COMPLETE} <= statuses


def preferred_region(
    key: str, preferences: tuple[int, ...] = (0, 1, 2), *, reverse: bool = False
) -> sl.Renderable[RenderTarget, object]:
    values = ("a" * 9, "b" * 6, "c" * 3)
    choices = tuple(
        sl.presentations.alternative(
            sl.paragraph(value, key="text"),
            key=str(i),
            fidelity=sl.presentations.equivalent(),
            preference=preferences[i],
        )
        for i, value in enumerate(values)
    )
    return sl.paginated(
        sl.presentations.alternatives(
            *(reversed(choices) if reverse else choices), content=sl.paragraph(values[0], key="text"), key="choice"
        ),
        key=key,
        title=key,
    )


@pytest.mark.parametrize("preferences", [(0, 1, 2), (0, 10, 20)])
@pytest.mark.parametrize("reverse", [False, True])
def test_fair_compromise_matches_independent_ordinal_oracle(preferences: tuple[int, ...], reverse: bool) -> None:
    node = sl.stack(
        preferred_region("a", preferences, reverse=reverse),
        preferred_region("b", preferences, reverse=reverse),
        key="root",
    )
    limits = V2Limits(total_text=12)
    rules = V2CompositionRules[RenderTarget](limits)
    result = search_composition(occurrence(node), rules, PlanningContext(WorkBudget(20000)), finalize=finish)
    feasible = {(a, b) for a, b in product(range(3), repeat=2) if (9, 6, 3)[a] + (9, 6, 3)[b] <= 12}
    expected = min(feasible, key=lambda ranks: (tuple(sorted(ranks, reverse=True)), ranks))
    choices = dict(result.allocation.selection)
    assert tuple(int(choices[OccurrenceId(("root", key, "choice"))]) for key in ("a", "b")) == expected == (1, 1)
    assert result.diagnostics.optimal
    # Explicitly fixed runs establish the feasible set independently of automatic
    # enumeration and its partition bound.
    observed = set()
    for a, b in product(range(3), repeat=2):
        selections = {OccurrenceId(("root", key, "choice")): str(value) for key, value in (("a", a), ("b", b))}
        try:
            search_composition(
                occurrence(node), rules, PlanningContext(WorkBudget(10000)), finalize=finish, selections=selections
            )
        except CompositionInfeasibleError:
            pass
        else:
            observed.add((a, b))
    assert observed == feasible


def test_explicit_region_priority_can_choose_first_and_third() -> None:
    node = sl.stack(preferred_region("a"), preferred_region("b"), key="root")
    result = search_composition(
        occurrence(node),
        V2CompositionRules[RenderTarget](V2Limits(total_text=12)),
        PlanningContext(WorkBudget(20000)),
        finalize=finish,
        policies={OccurrenceId(("root", "a")): RegionPolicy(priority=1)},
    )
    choices = dict(result.allocation.selection)
    assert choices[OccurrenceId(("root", "a", "choice"))] == "0"
    assert choices[OccurrenceId(("root", "b", "choice"))] == "2"


@pytest.mark.parametrize("strict,preference,expected", [(True, 0, "full"), (False, 0, "short"), (False, 1, "full")])
def test_authorized_loss_preference_and_detail_ties(strict: bool, preference: int, expected: str) -> None:
    source = sl.stack(sl.paragraph("A", key="a"), sl.paragraph("B", key="b"), key="source")
    node = sl.presentations.alternatives(
        sl.presentations.alternative(source, key="full", fidelity=sl.presentations.equivalent(), preference=1),
        sl.presentations.alternative(
            sl.paragraph("A", key="a"),
            key="short",
            fidelity=sl.presentations.losses(sl.presentations.omit("b")),
            preference=preference,
        ),
        content=source,
        key="choice",
    )
    result = search_composition(
        occurrence(node),
        V2CompositionRules[RenderTarget](),
        PlanningContext(WorkBudget(10000), strict=strict),
        finalize=finish,
    )
    assert dict(result.allocation.selection)[OccurrenceId(("root",))] == expected


def test_incomparable_losses_remain_in_the_nondominated_set() -> None:
    source = sl.stack(sl.paragraph("A", key="a"), sl.paragraph("B", key="b"), key="source")
    node = sl.presentations.alternatives(
        sl.presentations.alternative(
            sl.paragraph("A", key="a"), key="a", fidelity=sl.presentations.losses(sl.presentations.omit("b"))
        ),
        sl.presentations.alternative(
            sl.paragraph("B", key="b"), key="b", fidelity=sl.presentations.losses(sl.presentations.omit("a"))
        ),
        content=source,
        key="choice",
    )
    result = search_composition(
        occurrence(node),
        V2CompositionRules[RenderTarget](),
        PlanningContext(WorkBudget(10000), strict=False),
        finalize=finish,
    )
    assert len(result.nondominated) == 2
    assert dict(result.allocation.selection)[OccurrenceId(("root",))] == "a"


def test_partitions_match_exhaustive_multiaxis_oracle() -> None:
    lengths = ((90, 30, 70), (40, 80))
    node = sl.stack(
        *(
            sl.paginated(
                *(sl.paragraph("x" * size, key=str(i)) for i, size in enumerate(sizes)),
                key=str(region),
                title=str(region),
            )
            for region, sizes in enumerate(lengths)
        ),
        key="root",
    )
    limits = V2Limits(total_text=230, total_components=14)
    rules = V2CompositionRules[RenderTarget](limits)
    identities = tuple(OccurrenceId(("root", str(i))) for i in range(2))

    def partitions(size: int) -> list[tuple[int, ...]]:
        return [
            (*tuple(i + 1 for i, enabled in enumerate(mask) if enabled), size)
            for mask in product((False, True), repeat=size - 1)
        ]

    def page_costs(sizes: tuple[int, ...], cuts: tuple[int, ...]) -> list[tuple[int, int]]:
        return [
            (sum(sizes[start:end]) + (11 if len(cuts) > 1 else 0), end - start + (5 if len(cuts) > 1 else 0))
            for start, end in zip((0, *cuts[:-1]), cuts, strict=True)
        ]

    feasible: set[tuple[tuple[int, ...], ...]] = set()
    observed: set[tuple[tuple[int, ...], ...]] = set()
    for cuts in product(*(partitions(len(sizes)) for sizes in lengths)):
        if all(
            sum(cost[0] for cost in combination) <= limits.total_text
            and sum(cost[1] for cost in combination) <= limits.total_components
            for combination in product(*(page_costs(sizes, ends) for sizes, ends in zip(lengths, cuts, strict=True)))
        ):
            feasible.add(cuts)
        try:
            search_composition(
                occurrence(node),
                rules,
                PlanningContext(WorkBudget(20000)),
                finalize=finish,
                partitions=dict(zip(identities, cuts, strict=True)),
            )
        except CompositionInfeasibleError:
            pass
        else:
            observed.add(cuts)
    assert observed == feasible
    expected = min(feasible, key=lambda cuts: (sum(len(ends) - 1 for ends in cuts), cuts))
    result = search_composition(occurrence(node), rules, PlanningContext(WorkBudget(100000)), finalize=finish)
    assert tuple(result.allocation.regions[identity].cuts for identity in identities) == expected
    assert result.diagnostics.optimal


def test_character_hints_survive_wrappers_and_hard_budget_floors() -> None:
    node = sl.stack(*(sl.paragraph("x" * 4, key=str(i)) for i in range(4)), key="items").paged(
        key="r", chars=8, min_fill=7, widows=2
    )
    result = search_composition(
        occurrence(node),
        V2CompositionRules[RenderTarget](),
        PlanningContext(WorkBudget(100000)),
        finalize=finish,
    )
    assert result.allocation.regions[OccurrenceId(("root", "r"))].cuts == (2, 4)
    assert not any(result.nondominated[0].break_shortfalls)
    budgeted = sl.stack(
        sl.paragraph("x").budget(min=9, prefer=10), sl.paragraph("y").budget(min=9, prefer=10), key="root"
    )
    limits = V2Limits(total_text=17)
    with pytest.raises(CompositionInfeasibleError):
        search_composition(
            occurrence(budgeted),
            V2CompositionRules[RenderTarget](limits),
            PlanningContext(WorkBudget(10000), capacities=limits.capacities),
            finalize=finish,
        )


def test_resource_conflicts_only_reject_pages_where_uses_coexist() -> None:
    asset = sl.file(b"a", filename="first.schem")
    changed = replace(asset, name="second.schem")
    node = sl.paginated(sl.download(asset, key="a"), sl.download(changed, key="b"), key="r", title="R")
    result = search_composition(
        occurrence(node),
        V2CompositionRules[RenderTarget](),
        PlanningContext(WorkBudget(10000)),
        finalize=finish,
    )
    assert result.diagnostics.optimal
    assert result.allocation.regions[OccurrenceId(("root",))].cuts == (1, 2)
    assets = [next(iter(page.output.evaluation.resources.uses.values())).value for page in result.allocation.pages]
    assert all(isinstance(asset, Asset) for asset in assets)
    assert [asset.name for asset in assets if isinstance(asset, Asset)] == ["first.schem", "second.schem"]


def test_unbreakable_and_keep_with_next_survive_budget_wrappers() -> None:
    joined = sl.paragraph("aaa").keep_with_next().budget(min=0, prefer=30)
    node = sl.paginated(joined, sl.paragraph("bbb"), sl.paragraph("ccc"), key="r", title="R")
    result = search_composition(
        occurrence(node),
        V2CompositionRules[RenderTarget](),
        PlanningContext(WorkBudget(10000)),
        finalize=finish,
        partitions={OccurrenceId(("root",)): (2, 3)},
    )
    assert result.allocation.pages[0].output.evaluation.text[:2] == ("aaa", "bbb")
    with pytest.raises(LayoutInvariantError, match="legal boundaries"):
        search_composition(
            occurrence(node),
            V2CompositionRules[RenderTarget](),
            PlanningContext(WorkBudget(10000)),
            finalize=finish,
            partitions={OccurrenceId(("root",)): (1, 3)},
        )


def test_shared_asset_oracle_does_not_prune_a_costlier_standalone_offer() -> None:
    shared = sl.file(b"shared", filename="shared.schem")
    assets = (sl.file(b"left", filename="left.schem"), sl.file(b"right", filename="right.schem"))
    regions = []
    for index, asset in enumerate(assets):
        source = sl.download(asset, key="file")
        regions.append(
            sl.paginated(
                sl.presentations.alternatives(
                    sl.presentations.alternative(source, key="a", fidelity=sl.presentations.equivalent()),
                    sl.presentations.alternative(
                        sl.download(shared, key="file", label="extra text"),
                        key="b",
                        fidelity=sl.presentations.equivalent(),
                    ),
                    content=source,
                    key="choice",
                ),
                key=str(index),
                title=str(index),
            )
        )
    node = sl.stack(*regions, key="root")
    rules = V2CompositionRules[RenderTarget](V2Limits(attachments=1))
    feasible = set()
    observed = set()
    for a, b in product(("a", "b"), repeat=2):
        identities = {assets[0].key if a == "a" else shared.key, assets[1].key if b == "a" else shared.key}
        if len(identities) <= 1:
            feasible.add((a, b))
        try:
            search_composition(
                occurrence(node),
                rules,
                PlanningContext(WorkBudget(20000)),
                finalize=finish,
                selections={OccurrenceId(("root", "0", "choice")): a, OccurrenceId(("root", "1", "choice")): b},
            )
        except CompositionInfeasibleError:
            pass
        else:
            observed.add((a, b))
    assert observed == feasible == {("b", "b")}
    result = search_composition(occurrence(node), rules, PlanningContext(WorkBudget(30000)), finalize=finish)
    choices = dict(result.allocation.selection)
    assert tuple(choices[OccurrenceId(("root", str(index), "choice"))] for index in range(2)) == ("b", "b")
    assert result.diagnostics.optimal


def test_existing_budget_floor_and_new_hard_goal_share_one_capacity() -> None:
    node = sl.stack(
        sl.paragraph("a").budget(min=9, prefer=10), sl.paginated(sl.paragraph("b"), key="r", title="R"), key="root"
    )
    limits = V2Limits(total_text=17)
    with pytest.raises(CompositionInfeasibleError):
        search_composition(
            occurrence(node),
            V2CompositionRules[RenderTarget](limits),
            PlanningContext(WorkBudget(10000), capacities=limits.capacities),
            finalize=finish,
            policies={
                OccurrenceId(("root", "r")): RegionPolicy(goals=(AllocationGoal(Axis.DISPLAY_TEXT, 9, hard=True),))
            },
        )


def test_hidden_nested_assets_do_not_create_a_false_union_overflow() -> None:
    assets = (sl.file(b"a", filename="a.schem"), sl.file(b"b", filename="b.schem"))
    node = sl.paginated(
        *(sl.paginated(sl.download(asset, key="file"), key=str(i), title=str(i)) for i, asset in enumerate(assets)),
        key="outer",
        title="Outer",
    )
    result = search_composition(
        occurrence(node),
        V2CompositionRules[RenderTarget](V2Limits(attachments=1)),
        PlanningContext(WorkBudget(10000)),
        finalize=finish,
        partitions={OccurrenceId(("root",)): (1, 2)},
    )
    assert result.diagnostics.optimal
    assert len(result.allocation.pages) == 2
    assert all(len(page.output.evaluation.resources.uses) == 1 for page in result.allocation.pages)


@pytest.mark.parametrize("inner_fits,expected", [(True, "a"), (False, "b")])
def test_conditional_choices_only_charge_active_dissatisfaction(inner_fits: bool, expected: str) -> None:
    source = sl.paragraph("body", key="text")
    inner = sl.presentations.alternatives(
        sl.presentations.alternative(
            sl.paragraph("x" * (4 if inner_fits else 20), key="text"),
            key="preferred",
            fidelity=sl.presentations.equivalent(),
        ),
        sl.presentations.alternative(source, key="fallback", fidelity=sl.presentations.equivalent(), preference=10),
        content=source,
        key="inner",
    )
    node = sl.presentations.alternatives(
        sl.presentations.alternative(inner, key="a", fidelity=sl.presentations.equivalent()),
        sl.presentations.alternative(source, key="b", fidelity=sl.presentations.equivalent()),
        content=source,
        key="outer",
    )
    result = search_composition(
        occurrence(node),
        V2CompositionRules[RenderTarget](V2Limits(total_text=10)),
        PlanningContext(WorkBudget(20000)),
        finalize=finish,
    )
    assert dict(result.allocation.selection)[OccurrenceId(("root",))] == expected


def test_enclosing_floor_does_not_double_reserve_a_nested_hard_goal() -> None:
    node = sl.paginated(sl.paragraph("a"), key="r", title="R").budget(min=9, prefer=10)
    limits = V2Limits(total_text=9)
    result = search_composition(
        occurrence(node),
        V2CompositionRules[RenderTarget](limits),
        PlanningContext(WorkBudget(10000), capacities=limits.capacities),
        finalize=finish,
        policies={OccurrenceId(("root", "r")): RegionPolicy(goals=(AllocationGoal(Axis.DISPLAY_TEXT, 9, hard=True),))},
    )
    assert result.diagnostics.optimal


def test_fitting_preferred_representation_does_not_evaluate_inferior_choices() -> None:
    source = sl.paragraph("body", key="text")
    node = sl.presentations.alternatives(
        *(
            sl.presentations.alternative(
                source, key=f"choice-{index}", preference=index, fidelity=sl.presentations.equivalent()
            )
            for index in range(20)
        ),
        content=source,
        key="alternatives",
    )
    result = search_composition(
        occurrence(node),
        V2CompositionRules[RenderTarget](V2Limits()),
        PlanningContext(WorkBudget(100000)),
        finalize=finish,
    )

    assert result.diagnostics.optimal
    assert dict(result.allocation.selection)[OccurrenceId(("root",))] == "choice-0"
    assert result.diagnostics.certified_combinations == 1


def test_fitting_sibling_regions_do_not_certify_extra_page_turns() -> None:
    node = sl.stack(
        *(sl.paginated(*(sl.paragraph(str(i), key=str(i)) for i in range(8)), key=key) for key in ("left", "right")),
        key="root",
    )
    result = search_composition(
        occurrence(node), V2CompositionRules[RenderTarget](), PlanningContext(WorkBudget(100000)), finalize=finish
    )

    assert result.diagnostics.optimal
    assert [region.cuts for region in result.allocation.regions.values()] == [(8,), (8,)]
    assert result.diagnostics.certified_combinations == 1


@pytest.mark.parametrize(("char_limit", "component_limit", "priority"), [(12, 4, 0), (12, 4, 2), (15, 2, 0), (9, 3, 0)])
def test_text_flow_matches_every_fixed_assignment(char_limit: int, component_limit: int, priority: int) -> None:
    source = sl.stack(sl.paragraph("aaa", key="a"), sl.paragraph("bbb", key="b"), key="both")
    # Equivalent and lossy options can have the same size, with different source identities.
    options = (
        sl.presentations.alternative(
            sl.stack(sl.paragraph("aaaa", key="a"), sl.paragraph("bbbbb", key="b"), key="both"),
            key="full",
            fidelity=sl.presentations.equivalent(),
        ),
        sl.presentations.alternative(source, key="medium", preference=10, fidelity=sl.presentations.equivalent()),
        *(
            sl.presentations.alternative(
                sl.paragraph("xxx", key=keep),
                key=keep,
                preference=20,
                fidelity=sl.presentations.losses(sl.presentations.omit(drop)),
            )
            for keep, drop in (("a", "b"), ("b", "a"))
        ),
    )
    left = replace(sl.presentations.alternatives(*options, content=source, key="left"), priority=priority)
    right = sl.presentations.alternatives(*reversed(options), content=source, key="right")
    root = occurrence(sl.stack(right, left, key="body"))
    limits = V2Limits(total_text=char_limit, total_components=component_limit)
    rules = V2CompositionRules[RenderTarget](limits)

    def context() -> PlanningContext:
        return PlanningContext(WorkBudget(100_000), strict=False, capacities=limits.capacities)

    actual = search_composition(root, rules, context(), finalize=finish)
    assert actual.diagnostics.optimal and len(actual.diagnostics.text_flow_widths) == 2
    candidates = []
    for a, b in product(options, repeat=2):
        selections = {OccurrenceId(("root", key)): choice.key for key, choice in (("left", a), ("right", b))}
        try:
            fixed = search_composition(root, rules, context(), selections=selections, finalize=finish)
        except CompositionInfeasibleError:
            continue
        candidates.append(fixed)
    frontier = [
        candidate
        for candidate in candidates
        if not any(
            compare_quality(other.nondominated[0], candidate.nondominated[0]) == -1
            or (
                compare_quality(other.nondominated[0], candidate.nondominated[0]) == 0
                and other.nondominated[0].tie < candidate.nondominated[0].tie
            )
            for other in candidates
        )
    ]
    frontier.sort(key=lambda result: result.nondominated[0].tie)
    assert actual.nondominated == tuple(result.nondominated[0] for result in frontier)
    assert actual.allocation.selection == frontier[0].allocation.selection
    assert actual.allocation.select().body == frontier[0].allocation.select().body


def test_text_flow_declines_an_opaque_unselected_branch() -> None:
    source = sl.paragraph("long text", key="text")
    group = sl.presentations.alternatives(
        sl.presentations.alternative(source, key="full", fidelity=sl.presentations.equivalent()),
        sl.presentations.alternative(
            sl.paragraph("x", key="text"), key="short", preference=1, fidelity=sl.presentations.equivalent()
        ),
        sl.presentations.alternative(
            sl.section(source, key="section"), key="panel", preference=2, fidelity=sl.presentations.equivalent()
        ),
        content=source,
        key="first",
    )
    root = occurrence(sl.stack(group, replace(group, key="second")))
    limits = V2Limits(total_text=12)
    result = search_composition(
        root,
        V2CompositionRules[RenderTarget](limits),
        PlanningContext(WorkBudget(100_000), capacities=limits.capacities),
        finalize=finish,
    )
    assert result.diagnostics.optimal
    assert result.diagnostics.text_flow_widths == ()


def test_v2_plan_merges_independent_choices_under_the_default_budget() -> None:
    target = components_v2_target(AdapterProfile(DiscordAdapter, "test", "1"), limits=V2Limits(total_text=48))
    source = sl.paragraph("xxx", key="text")
    alternatives = tuple(
        sl.presentations.alternative(
            sl.presentations.present_text(sl.presentations.ref("text"), "x" * (length - 3), key="label"),
            key=str(length),
            preference=rank,
            fidelity=sl.presentations.equivalent(),
        )
        for rank, length in enumerate((9, 6, 3))
    )
    document = sl.stack(*(sl.presentations.alternatives(*alternatives, content=source, key=str(i)) for i in range(8)))
    result = sl.planning.plan(document, target=target)
    search = result.report.search
    assert search is not None and search.optimal
    assert search.text_flow_widths == (3, 5, 7, 9, 11, 11, 10, 9)
    assert search.target_evaluations == 2
    assert result.cost.get(Axis.DISPLAY_TEXT) == 48
