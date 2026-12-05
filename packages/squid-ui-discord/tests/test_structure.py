"""Structural degradation: entry importance and Variants, the component-budget policy."""

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import squid_ui as sl
from squid_ui import Renderable, paragraph
from squid_ui.authoring.adaptations import Importance
from squid_ui.authoring.presentations import Replacement, corresponds, losses, ref
from squid_ui.authoring.semantic import ListItem
from squid_ui.ext.discord import DISCORD_V2_DPY27, render_message
from squid_ui.ext.discord import (
    V2_LIMITS as LIMITS,
)
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.navigation_controls import default_nav
from squid_ui.ext.discord.primitives import (
    ControlGroup,
    Fidelity,
    Lines,
    LinkButton,
    Paginate,
    Panel,
    Row,
    Section,
    Text,
    Variant,
    Variants,
)
from squid_ui.ext.discord.primitives.nodes import Node
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.allocation import AllocationSnapshot
from squid_ui.planning.composition import LocalCapacityExceeded
from squid_ui.planning.composition_search import CompositionInfeasibleError, CompositionSearchExhaustedError
from squid_ui.planning.result import PlanResult
from squid_ui.selectors import query, select
from tests.support.planning import retained_allocation


async def _ignore(_event: object) -> None: ...


def _planned(nodes: Sequence[Renderable[ComponentsV2Target]], **options) -> PlanResult[discord_scene.ComponentsV2]:
    """Ladders are planner decisions, so structural behaviour is observed through plan()."""
    return plan(nodes, target=DISCORD_V2_DPY27, **options)


def _text(result: PlanResult[discord_scene.ComponentsV2]) -> str:
    return "\n".join(match.node.content for match in query(result.scene, select(discord_scene.Text)).all())


def _components(result: PlanResult[discord_scene.ComponentsV2]) -> int:
    """What the drawn view will hold, counted the same way the planner budgets it."""

    def count(children: Sequence[discord_scene.Node]) -> int:
        total = 0
        for child in children:
            match child:
                case discord_scene.Panel(children=inner):
                    total += 1 + count(inner)
                case discord_scene.Section(texts=texts):
                    total += 2 + len(texts)
                case discord_scene.Row(items=items):
                    total += 1 + len(items)
                case discord_scene.Select():
                    total += 2
                case _:
                    total += 1
        return total

    return count(result.scene.expect_body(discord_scene.ComponentsV2).children)


@pytest.mark.parametrize(
    ("label", "key", "description", "limit"),
    [
        ("x" * 104, "bad", None, "select.option.label"),
        ("Bad", "x" * 104, None, "select.option.value"),
        ("Bad", "bad", "x" * 104, "select.option.description"),
    ],
)
@pytest.mark.parametrize("fixed", [False, True])
def test_invalid_option_rules_out_every_page_split(label, key, description, limit, fixed) -> None:
    picker = sl.choices(
        *(sl.choice(str(i), key=str(i)) for i in range(24)),
        sl.choice(label, key=key, description=description),
        key="picker",
        on_change=_ignore,
    )
    identity = OccurrenceId(("root", "picker"))
    options = CompositionOptions(automatic=True, partitions={identity: (24, 25)} if fixed else {})
    with pytest.raises(CompositionInfeasibleError) as caught:
        _planned([picker], composition=options)

    diagnostics = caught.value.diagnostics
    assert diagnostics.target_evaluations == 0
    (violation,) = diagnostics.violations
    assert isinstance(violation, LocalCapacityExceeded)
    assert violation.occurrence.path[-2:] == ("@option", "24")
    assert (violation.limit, violation.used, violation.capacity) == (limit, 104, 100)


def test_native_section_wrappers_prove_component_overflow() -> None:
    sections = [Section((Text(f"Section {index}"),), LinkButton("Open", "https://e.invalid")) for index in range(14)]

    with pytest.raises(CompositionInfeasibleError) as caught:
        _planned(sections)

    diagnostics = caught.value.diagnostics
    (overflow,) = diagnostics.unavoidable_overflow
    assert (overflow.axis, overflow.used, overflow.capacity) == ("components", 42, 40)
    assert diagnostics.target_evaluations == 1


def test_select_option_count_guides_page_splits() -> None:
    picker = sl.choices(*(sl.choice(str(i), key=str(i)) for i in range(26)), key="picker", on_change=_ignore)
    result = _planned([picker])
    allocation = retained_allocation(result)
    assert isinstance(allocation, AllocationSnapshot)
    (region,) = allocation.regions.values()
    assert len(region.cuts) == 2
    assert region.cuts[0] <= 25
    assert region.cuts[1] - region.cuts[0] <= 25
    assert result.metrics.target_evaluations == result.metrics.certified_combinations


def test_button_limit_leaves_a_valid_select_representation() -> None:
    navigation = sl.navigation(
        sl.nav_option("x" * 81, key="long"),
        sl.nav_option("Short", key="short"),
        key="navigation",
        display=sl.semantic.NavigationDisplay.INDIVIDUAL,
    )
    result = _planned([navigation])
    (menu,) = query(result.scene, select(discord_scene.Select)).all()
    assert [option.value for option in menu.node.options] == ["long", "short"]


def _selected_rungs(result: PlanResult[discord_scene.ComponentsV2]) -> list[int]:
    assert isinstance(retained_allocation(result), AllocationSnapshot)
    return [int(key.removeprefix("rung-")) for _, key in result.report.selected_offers if key.startswith("rung-")]


def _under_pressure(entries: tuple[ListItem | str, ...], *, spare: int) -> str:
    """Solve a spilling list with only ``spare`` characters left for it."""
    filler = Text("x" * (LIMITS.total_text - spare), priority=10)
    return _text(_planned([filler, sl.bullets(*entries, key="entries", flows=True).spill()]))


class TestEntryImportance:
    def test_the_least_important_entry_spills_first(self):
        entries = (
            sl.bullet("keep me", importance=Importance.HIGH),
            "middling",
            sl.bullet("expendable", importance=Importance.LOW),
        )
        rendered = _under_pressure(entries, spare=24)
        assert "keep me" in rendered
        assert "expendable" not in rendered

    def test_ties_still_spill_from_the_tail(self):
        first = "first" * 4
        third = "third" * 4
        rendered = _under_pressure((first, "second" * 4, third), spare=55)
        assert first in rendered
        assert third not in rendered

    def test_a_plain_string_entry_has_normal_importance(self):
        rendered = _under_pressure((sl.bullet("urgent", importance=Importance.HIGH), "ordinary" * 4), spare=25)
        assert "urgent" in rendered
        assert "ordinary" not in rendered

    def test_importance_does_not_reorder_what_survives(self):
        entries = (
            sl.bullet("tail", importance=Importance.HIGH),
            sl.bullet("head", importance=Importance.LOW),
            "middle",
        )
        rendered = _under_pressure(entries, spare=4000)
        assert rendered.splitlines()[-3:] == ["• tail", "• head", "• middle"]


def _text_ladder(*nodes: Node, priority: int = 0) -> Variants[Any]:
    """Declare equivalent prose shapes for tests of component allocation."""
    return Variants(
        tuple(Variant((node,), correspondence=(corresponds("@content", "source"),)) for node in nodes),
        content=paragraph("Fixture content", key="source"),
        priority=priority,
    )


def _ladder_document(count: int, *, priorities: list[int] | None = None) -> list[Variants[Any]]:
    """Four-component prose panels with an equivalent single-text presentation."""
    ranks = priorities if priorities is not None else [0] * count
    return [
        _text_ladder(
            Panel((Text(f"panel {index}"), Text("detail"), Text("more detail"))),
            Text(f"line {index}"),
            priority=rank,
        )
        for index, rank in enumerate(ranks)
    ]


class TestVariants:
    def test_a_document_that_fits_keeps_every_first_rung(self):
        result = _planned(_ladder_document(3))
        assert result.report.events == ()
        assert _components(result) == 3 * 4
        assert "panel 0" in _text(result)

    def test_stepping_brings_an_oversized_document_under_the_limit(self):
        result = _planned(_ladder_document(12))
        assert _components(result) <= LIMITS.total_components
        assert any(_selected_rungs(result))

    def test_it_steps_the_lowest_priority_ladders_first(self):
        rendered = _text(_planned(_ladder_document(12, priorities=list(range(12)))))
        assert "line 0" in rendered  # lowest priority: stepped
        assert "panel 11" in rendered  # highest priority: kept whole

    def test_stepping_stops_as_soon_as_the_document_fits(self):
        # 11 panels is 44 components; one step frees three, which is not enough for 40.
        assert sum(rung > 0 for rung in _selected_rungs(_planned(_ladder_document(11)))) == 2

    def test_a_document_with_nothing_left_to_step_still_reports_the_overflow(self):
        panels = [
            Panel(children=(Text(f"panel {index}"), Row((LinkButton("open", "https://e.invalid"),))))
            for index in range(12)
        ]
        with pytest.raises(CompositionInfeasibleError):
            _planned(panels, strict=True)

    def test_a_later_rung_can_resolve_a_hard_failure_without_component_pressure(self):
        # plan() raises on an unresolved failure, so reaching a scene at all is the assertion.
        result = _planned([Variants.of(Text("x" * 5000), Text("plain"))])

        assert _text(result) == "plain"

    def test_the_bounded_fallback_can_resolve_a_hard_failure(self):
        hard = Variants.of(Text("x" * 5000), Text("plain"))
        unrelated = Variants.of(Text("preferred"), Text("alternate"))

        with pytest.raises(CompositionSearchExhaustedError):
            _planned([hard, unrelated], search_budget=2)
        result = _planned([hard, unrelated])
        assert "plain" in _text(result)

    def test_reused_ladder_values_still_step_one_occurrence_at_a_time(self):
        shared = _ladder_document(1)[0]
        result = _planned([shared] * 11)
        assert sum(rung > 0 for rung in _selected_rungs(result)) == 2
        assert _text(result).count("line 0") == 2
        assert _text(result).count("panel 0") == 9

    def test_a_later_rung_can_expose_another_ladder(self):
        regular = _ladder_document(9, priorities=[10] * 9)
        inner = _text_ladder(
            Panel((Text("inner panel"), Text("detail"), Text("more detail"))),
            Text("inner line"),
        )
        outer = _text_ladder(
            Panel(tuple(Text(f"outer {index}") for index in range(5))),
            inner,
            priority=-1,
        )
        result = _planned([*regular, Text("filler"), outer])
        assert _components(result) <= LIMITS.total_components
        assert "inner line" in _text(result)
        assert sum(rung > 0 for rung in _selected_rungs(result)) == 2

    def test_pagination_controls_participate_in_the_ladder_budget(self):
        entries = tuple(f"entry {index}" for index in range(20))
        result = _planned(
            [*_ladder_document(9), Lines(entries, overflow=Paginate(key="entries", per=10))], nav=default_nav
        )
        assert [pager.pages for pager in result.scene.pagers] == [2]
        assert _components(result) <= LIMITS.total_components
        assert any(_selected_rungs(result))

    def test_strict_mode_accepts_a_required_step_to_an_exact_rung(self):
        """Stepping is not loss; a smaller faithful shape is exactly what strict asked for."""
        result = _planned(_ladder_document(11), strict=True)

        assert _components(result) <= LIMITS.total_components
        assert sum(rung > 0 for rung in _selected_rungs(result)) == 2

    def test_strict_mode_rejects_a_required_step_to_a_lossy_rung(self):
        lossy = [
            replace(
                ladder,
                variants=(
                    ladder.variants[0],
                    replace(ladder.variants[1], fidelity=Fidelity.LOSSY, contract=losses(Replacement(ref("source")))),
                ),
            )
            for ladder in _ladder_document(11)
        ]
        with pytest.raises(CompositionInfeasibleError):
            _planned(lossy, strict=True)


class TestVariantLadders:
    """Behaviour that only exists once a ladder can be longer than two rungs."""

    @staticmethod
    def _rungs(index: int) -> Variants:
        """A three-rung ladder costing 5, 3 and 1 components, all of whose text may be cut."""
        return _text_ladder(
            Panel(children=tuple(Text(f"p{index}.{step}") for step in range(4))).truncate(),
            Panel(children=tuple(Text(f"h{index}.{step}") for step in range(2))).truncate(),
            Text(f"line {index}").truncate(),
        )

    def test_equal_priority_ladders_step_breadth_first(self) -> None:
        # Nine ladders at 5 components each is 45; the limit is 40, and the first step of
        # each ladder frees two, so exactly three ladders reach their middle rung.
        result = _planned([self._rungs(index) for index in range(9)])
        rendered = _text(result)
        assert _components(result) <= LIMITS.total_components
        assert "h0.0" in rendered  # stepped once, not straight to the last rung
        # Three ladders take rung 1; none takes rung 2 while a sibling is still at rung 0.
        assert sum(f"h{index}.0" in rendered for index in range(9)) == 3
        assert not any(f"line {index}" in rendered for index in range(9))
        assert _selected_rungs(result) == [1, 1, 1, 0, 0, 0, 0, 0, 0]

    def test_priority_still_outranks_rung_depth(self):
        # Eight ladders at 5 plus four filler texts is 44 against a ceiling of 40, and each
        # step frees two — so the cheapest ladder is walked to its last rung before any
        # equal-priority sibling gives up its first.
        ladders = [self._rungs(index) for index in range(8)]
        ladders[0] = replace(ladders[0], priority=-10)
        filler = [Text(f"filler {index}") for index in range(4)]
        rendered = _text(_planned([*ladders, *filler]))
        assert "line 0" in rendered  # the low-priority ladder is exhausted first
        assert all(f"p{index}.0" in rendered for index in range(1, 8))

    def test_global_search_skips_an_equal_priority_step_that_saves_nothing(self) -> None:
        filler = [Text(f"filler {index}") for index in range(37)]
        ineffective = Variants.of(Text("a preferred"), Text("a alternate"))
        effective = _text_ladder(Panel((Text("b preferred"), Text("b detail"))), Text("b alternate"))

        result = _planned([*filler, ineffective, effective])
        rendered = _text(result)

        assert _components(result) <= LIMITS.total_components
        assert "a preferred" in rendered
        assert "a alternate" not in rendered
        assert "b alternate" in rendered
        assert result.metrics.target_evaluations > 0

    def test_variant_search_budget_returns_the_best_incumbent_and_reports_fallback(self) -> None:
        filler = [Text(f"filler {index}") for index in range(37)]
        ineffective = Variants.of(Text("a preferred"), Text("a alternate"))
        effective = _text_ladder(Panel((Text("b preferred"), Text("b detail"))), Text("b alternate"))

        with pytest.raises(CompositionSearchExhaustedError) as error:
            _planned([*filler, ineffective, effective], search_budget=2)
        assert error.value.diagnostics.work_used <= 2


def test_a_bare_ladder_plans_to_its_first_rung() -> None:
    """The planner resolves ladders; a scene must never carry one."""
    result = _planned([Variants.of(Text("rich"), Text("plain"))])
    assert _text(result) == "rich"
    assert _components(result) == 1


def test_a_rung_may_lower_to_several_nodes() -> None:
    """A ControlGroup rung becomes one Row per five buttons, without a wrapper."""
    buttons = tuple(LinkButton(f"b{index}", "https://e.invalid") for index in range(8))

    # All buttons must survive each candidate; the alternative splits them into rows.
    ladder = Variants(
        (
            Variant((ControlGroup(buttons),)),
            Variant(
                (Row(buttons[:5]), Row(buttons[5:])),
                correspondence=tuple(
                    corresponds(ref("@content", f"@{index // 5}", f"@{index % 5}"), ref("@content", "@0", f"@{index}"))
                    for index in range(8)
                ),
            ),
        )
    )
    document = plan([ladder], target=DISCORD_V2_DPY27).scene
    # Two rows of five and three spliced in place, not wrapped in a Panel that would cost
    # the very container component the ladder exists to save.
    assert [
        len(child.items)
        for child in document.expect_body(discord_scene.ComponentsV2).children
        if isinstance(child, discord_scene.Row)
    ] == [5, 3]
    assert len(document.expect_body(discord_scene.ComponentsV2).children) == 2


@settings(deadline=None)
@given(st.integers(min_value=1, max_value=20))
def test_enough_steps_always_bring_the_document_within_limits(count: int) -> None:
    rendered = render_message(_ladder_document(count))
    assert _components(rendered.plan) <= LIMITS.total_components
