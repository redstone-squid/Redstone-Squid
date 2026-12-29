from dataclasses import replace
from itertools import product

import pytest

import squid_ui as ui
from squid_ui.authoring.adaptations import Importance
from squid_ui.content.assets import Asset
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.composition.v2 import V2CompositionRules
from squid_ui.planning.allocation_policy import compare_quality
from squid_ui.planning.composition import (
    BuiltComposition,
    OccurrenceId,
    PlanningContext,
    SemanticOccurrence,
    WorkBudget,
)
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.planning.search.coordinator import search_composition
from squid_ui.planning.semantic_index import semantic_graph
from squid_ui.target_types import RenderTarget


def occurrence(node: ui.Renderable[RenderTarget, object]) -> SemanticOccurrence[RenderTarget]:
    graph = semantic_graph(node)
    root = next(reference for reference, unit in graph.units.items() if unit.parent is None)
    return SemanticOccurrence(OccurrenceId(("root",)), graph, root)


def finish[R, B, P, C](built: BuiltComposition[R, B, P], context: PlanningContext) -> BuiltComposition[R, B, P]:
    context.work.consume()
    return built


def test_joint_sibling_pages_are_certified_and_cursor_independent() -> None:
    node = ui.stack(
        *(
            ui.paginated(*(ui.paragraph(text, key=str(i)) for i, text in enumerate(values)), key=key, title=key)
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


def test_nested_regions_only_certify_visible_combinations() -> None:
    node = ui.paginated(
        ui.paginated(ui.paragraph("a"), ui.paragraph("b"), key="inner", title="Inner"),
        ui.paragraph("c"),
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


def test_empty_region_is_valid_and_impossible_atom_is_infeasible() -> None:
    empty = search_composition(
        occurrence(ui.paginated(key="empty", title="Empty")),
        V2CompositionRules[RenderTarget](),
        PlanningContext(WorkBudget(1000)),
        finalize=finish,
    )
    assert len(empty.allocation.pages) == 1
    with pytest.raises(CompositionInfeasibleError):
        search_composition(
            occurrence(ui.paginated(ui.paragraph("x" * 100), key="r", title="R")),
            V2CompositionRules[RenderTarget](V2Limits(total_text=10)),
            PlanningContext(WorkBudget(10000)),
            finalize=finish,
        )


def preferred_region(
    key: str, preferences: tuple[int, ...] = (0, 1, 2), *, reverse: bool = False
) -> ui.Renderable[RenderTarget, object]:
    values = ("a" * 9, "b" * 6, "c" * 3)
    choices = tuple(
        ui.presentations.alternative(
            ui.paragraph(value, key="text"),
            key=str(i),
            fidelity=ui.presentations.equivalent(),
            preference=preferences[i],
        )
        for i, value in enumerate(values)
    )
    return ui.paginated(
        ui.presentations.alternatives(
            *(reversed(choices) if reverse else choices), content=ui.paragraph(values[0], key="text"), key="choice"
        ),
        key=key,
        title=key,
    )


@pytest.mark.parametrize("preferences", [(0, 1, 2), (0, 10, 20)])
@pytest.mark.parametrize("reverse", [False, True])
def test_fair_compromise_matches_independent_ordinal_oracle(preferences: tuple[int, ...], reverse: bool) -> None:
    node = ui.stack(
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


@pytest.mark.parametrize(
    ("lengths", "total_text", "total_components"),
    [
        (((90, 30, 70), (40, 80)), 230, 14),
        # One region is filled page by page.
        (((90, 30, 70, 20, 60, 40, 50),), 150, 40),
    ],
)
def test_partitions_match_exhaustive_multiaxis_oracle(
    lengths: tuple[tuple[int, ...], ...], total_text: int, total_components: int
) -> None:
    node = ui.stack(
        *(
            ui.paginated(
                *(ui.paragraph("x" * size, key=str(i)) for i, size in enumerate(sizes)),
                key=str(region),
                title=str(region),
            )
            for region, sizes in enumerate(lengths)
        ),
        key="root",
    )
    limits = V2Limits(total_text=total_text, total_components=total_components)
    rules = V2CompositionRules[RenderTarget](limits)
    identities = tuple(OccurrenceId(("root", str(i))) for i in range(len(lengths)))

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
    # Fewest pages, then the fullest early pages.
    expected = min(
        feasible,
        key=lambda cuts: (sum(len(ends) - 1 for ends in cuts), tuple(tuple(-end for end in ends) for ends in cuts)),
    )
    result = search_composition(occurrence(node), rules, PlanningContext(WorkBudget(100000)), finalize=finish)
    assert tuple(result.allocation.regions[identity].cuts for identity in identities) == expected
    assert result.diagnostics.optimal


def test_resource_conflicts_only_reject_pages_where_uses_coexist() -> None:
    asset = ui.file(b"a", filename="first.schem")
    changed = replace(asset, name="second.schem")
    node = ui.paginated(ui.download(asset, key="a"), ui.download(changed, key="b"), key="r", title="R")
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


@pytest.mark.parametrize(("char_limit", "component_limit", "priority"), [(12, 4, 0), (12, 4, 2), (15, 2, 0), (9, 3, 0)])
def test_text_flow_matches_every_fixed_assignment(char_limit: int, component_limit: int, priority: int) -> None:
    source = ui.stack(ui.paragraph("aaa", key="a"), ui.paragraph("bbb", key="b"), key="both")
    # Equivalent and lossy options can have the same size, with different source identities.
    options = (
        ui.presentations.alternative(
            ui.stack(ui.paragraph("aaaa", key="a"), ui.paragraph("bbbbb", key="b"), key="both"),
            key="full",
            fidelity=ui.presentations.equivalent(),
        ),
        ui.presentations.alternative(source, key="medium", preference=10, fidelity=ui.presentations.equivalent()),
        *(
            ui.presentations.alternative(
                ui.paragraph("xxx", key=keep),
                key=keep,
                preference=20,
                fidelity=ui.presentations.losses(ui.presentations.omit(drop)),
            )
            for keep, drop in (("a", "b"), ("b", "a"))
        ),
    )
    left = replace(ui.presentations.alternatives(*options, content=source, key="left"), priority=priority)
    right = ui.presentations.alternatives(*reversed(options), content=source, key="right")
    root = occurrence(ui.stack(right, left, key="body"))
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


def test_crowded_texts_share_the_space_that_more_important_text_leaves() -> None:
    crowded = [ui.note("x" * 400, importance=Importance.LOW).truncate() for _ in range(8)]
    important = ui.note("y" * 400, importance=Importance.HIGH).truncate()
    limits = V2Limits(total_text=2000)
    result = search_composition(
        # A choice without an importance rules out the exact solver for independent text.
        occurrence(ui.stack(*crowded, important, ui.fallback(ui.paragraph("full"), ui.paragraph("f")))),
        V2CompositionRules[RenderTarget](limits),
        PlanningContext(WorkBudget(1_000_000), strict=False, capacities=limits.capacities),
        finalize=finish,
    )
    kept = [int(key.removeprefix("shorten-")) for _, key in result.allocation.selection if key.startswith("shorten-")]
    assert len(kept) == len(crowded)
    assert max(kept) - min(kept) <= 1
    # Each shortened text ends in an ellipsis, and Discord writes a note as "-# text".
    written = sum(kept) + len(kept) + 400 + len("-# ") * (len(crowded) + 1) + len("full")
    assert written == limits.total_text
    assert result.diagnostics.work_used < 200_000
