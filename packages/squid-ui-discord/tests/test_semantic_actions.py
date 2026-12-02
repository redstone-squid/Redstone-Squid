"""Discord ActionControls adaptation, routing, and sticky presentation state."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

from squid_ui import fallback, truncate
from squid_ui.authoring.document import Asset, InlineAsset
from squid_ui.authoring.presentations import corresponds
from squid_ui.authoring.semantic import (
    ActionControl,
    ActionControls,
    ControlDisplay,
    ControlGroup,
    Download,
    Emphasis,
    Flexibility,
    Link,
    List,
    ListItem,
    Paragraph,
    Stack,
)
from squid_ui.ext.discord import DISCORD_V2_DPY27
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.primitives import Lines, Paginate, Panel, Sep, Text, Variant, Variants, alts
from squid_ui.ext.discord.primitives.nodes import Node
from squid_ui.interactions import ActionEvent, ActionMode
from squid_ui.overflow import Never
from squid_ui.pages import PagePosition
from squid_ui.planning import plan
from squid_ui.planning.action_projection import ActionAllocation
from squid_ui.planning.allocation import AllocationSnapshot
from squid_ui.planning.allocation_policy import SearchCompletion
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.composition_search import CompositionSearchExhaustedError
from squid_ui.planning.result import PlanResult
from squid_ui.runtime import PresentationState
from squid_ui.selectors import query, select
from tests.support.planning import retained_allocation


async def _act(event: ActionEvent) -> None: ...


def _actions(count: int, *, handler: Callable[[ActionEvent], Awaitable[None]] = _act) -> tuple[ActionControl, ...]:
    return tuple(ActionControl(f"action.{index}", f"Action {index + 1}", handler) for index in range(count))


def _text_variants(*nodes: Node, priority: int = 0) -> Variants[Any]:
    return Variants(
        tuple(Variant((node,), correspondence=(corresponds("@content", "source"),)) for node in nodes),
        content=Paragraph("Details", key="source"),
        priority=priority,
    )


def _visible_action_keys(result: Any) -> set[str]:
    allocation = retained_allocation(result)
    source = allocation.source if isinstance(allocation, ActionAllocation) else allocation
    assert isinstance(source, AllocationSnapshot)
    keys: set[str] = set()
    for page in source.pages:
        output = allocation.select(dict(page.coordinates))
        for match in query(output.scene, select(discord_scene.Button).union(select(discord_scene.Select))).all():
            node = match.node
            if isinstance(node, discord_scene.Button) and node.action.startswith("action."):
                keys.add(node.action)
                assert node.action in output.bindings
            elif isinstance(node, discord_scene.Select):
                keys.update(option.value for option in node.options if option.value.startswith("action."))
                assert node.action in output.bindings
    return keys


def test_thirty_six_actions_remain_reachable_across_certified_pages() -> None:
    result = plan(ActionControls(_actions(36), key="demo"), target=DISCORD_V2_DPY27)
    assert _visible_action_keys(result) == {f"action.{index}" for index in range(36)}
    assert result.report.search is not None
    assert result.report.search.completion in (SearchCompletion.COMPLETE, SearchCompletion.EXHAUSTED)


def test_explicit_action_groups_never_merge() -> None:
    document = ActionControls(
        (
            ControlGroup("files", _actions(10)),
            ControlGroup(
                "admin", tuple(ActionControl(f"admin.{index}", f"Admin {index}", _act) for index in range(10))
            ),
        ),
        key="toolbar",
        display=ControlDisplay.GROUPED,
    )

    result = plan(document, target=DISCORD_V2_DPY27)
    rows = [
        node
        for node in result.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Row)
    ]
    for row in rows:
        labels = [button.label or "" for button in row.items if isinstance(button, discord_scene.Button)]
        assert all(label.startswith("Action") for label in labels) or all(label.startswith("Admin") for label in labels)
    assert sum(len(row.items) for row in rows) == 20


def test_strong_actions_and_links_remain_direct_unless_grouping_is_granted() -> None:
    strong = ActionControl("delete", "Delete", _act, emphasis=Emphasis.STRONG)
    grouped = ActionControl("archive", "Archive", _act)
    link = Link("docs", "Docs", "https://example.invalid")

    result = plan(
        ActionControls((strong, grouped, link), key="mixed", display=ControlDisplay.GROUPED),
        target=DISCORD_V2_DPY27,
    )

    picker = next(
        node
        for node in result.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Select)
    )
    rows = [
        node
        for node in result.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Row)
    ]
    assert [option.value for option in picker.options] == ["archive"]
    assert any(isinstance(item, discord_scene.Button) and item.action == "delete" for row in rows for item in row.items)
    assert sum(len(row.items) for row in rows) == 2


def test_grouped_route_keeps_the_selected_actions_policy_and_handler() -> None:
    action = ActionControl("read", "Read", _act, mode=ActionMode.PARALLEL_READ)
    result = plan(ActionControls((action,), key="demo", display=ControlDisplay.GROUPED), target=DISCORD_V2_DPY27)
    picker = next(
        node
        for node in result.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Select)
    )

    routed = result.bindings[picker.action].routed(("read",))

    assert routed is not None
    assert routed.key == "read"
    assert routed.handler is _act
    assert routed.mode is ActionMode.PARALLEL_READ


def test_actions_choose_a_global_fit_instead_of_root_pagination() -> None:
    dense_document = (
        *(Paragraph(f"component {index}") for index in range(35)),
        ActionControls(_actions(5), key="demo"),
    )

    dense = plan(dense_document, target=DISCORD_V2_DPY27)
    roomy = plan(ActionControls(_actions(5), key="demo"), target=DISCORD_V2_DPY27)

    assert not dense.scene.pagers
    assert (
        sum(
            isinstance(node, discord_scene.Select)
            for node in dense.scene.expect_body(discord_scene.ComponentsV2).children
        )
        == 1
    )
    assert (
        sum(
            len(node.items)
            for node in roomy.scene.expect_body(discord_scene.ComponentsV2).children
            if isinstance(node, discord_scene.Row)
        )
        == 5
    )


def test_actions_find_a_global_fit_alongside_a_local_pager() -> None:
    document = (
        *(Paragraph(f"component {index}") for index in range(33)),
        Lines(("first", "second"), overflow=Paginate(key="local", per=1)),
        ActionControls(_actions(5), key="demo"),
    )

    result = plan(document, target=DISCORD_V2_DPY27)

    assert result.certificate is CertificateScope.FAMILY
    assert any(
        isinstance(node, discord_scene.Select) for node in result.scene.expect_body(discord_scene.ComponentsV2).children
    )
    assert result.metrics.target_evaluations > 0
    assert [(pager.key, pager.pages) for pager in result.scene.pagers] == [("local", 2)]


def test_inactive_fallbacks_do_not_replace_the_primary_or_publish_effects() -> None:
    session = PresentationState()
    inactive = Stack(tuple(ActionControls(_actions(1), key=f"inactive-{index}") for index in range(9)))
    document = (
        *(Paragraph(f"component {index}") for index in range(35)),
        fallback(Paragraph("primary"), inactive),
        ActionControls(_actions(5), key="visible", flexibility=Flexibility.STABLE),
    )

    result = plan(document, target=DISCORD_V2_DPY27, session=session)

    assert any(
        isinstance(node, discord_scene.Select) for node in result.scene.expect_body(discord_scene.ComponentsV2).children
    )
    assert "primary" in _texts(result)
    assert not any(event.code == "composition.effect" for event in result.report.events)


def test_fallback_axes_are_discovered_when_their_rung_becomes_reachable() -> None:
    document = (
        *(Paragraph(f"component {index}") for index in range(35)),
        fallback(
            Stack(tuple(Paragraph(f"primary {index}") for index in range(10))),
            ActionControls(_actions(5), key="fallback-actions"),
        ),
    )

    result = plan(document, target=DISCORD_V2_DPY27)

    assert any(event.code == "composition.effect" and event.message == "Replacement" for event in result.report.events)
    assert (
        sum(
            isinstance(node, discord_scene.Select)
            for node in result.scene.expect_body(discord_scene.ComponentsV2).children
        )
        == 1
    )


def test_degraded_global_fit_prefers_less_loss_before_display_preference() -> None:
    structural_fallback = _text_variants(
        Panel(tuple(Sep() for _ in range(35))),
        Text("compact details"),
        priority=10,
    )
    document = (
        Text("x" * 5000, overflow=alts("summary")),
        structural_fallback,
        ActionControls(_actions(5), key="demo"),
    )

    result = plan(document, target=DISCORD_V2_DPY27)

    assert any(
        isinstance(node, discord_scene.Select) for node in result.scene.expect_body(discord_scene.ComponentsV2).children
    )
    assert "compact details" not in {
        node.content
        for node in result.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Text)
    }
    assert result.certificate is CertificateScope.FAMILY


@pytest.mark.parametrize("count", [5, 36, 76])
def test_action_counts_preserve_every_control(count: int) -> None:
    result = plan(ActionControls(_actions(count), key="demo"), target=DISCORD_V2_DPY27)
    assert _visible_action_keys(result) == {f"action.{index}" for index in range(count)}


@pytest.mark.parametrize(("initial", "changed"), [(5, 5), (5, 36), (36, 5), (36, 76), (76, 36)])
def test_changed_actions_recertify_the_current_controls(initial: int, changed: int) -> None:
    session = PresentationState()
    first = plan(ActionControls(_actions(initial), key="demo"), target=DISCORD_V2_DPY27, session=session)
    session.apply_updates(first.session_updates)
    result = plan(ActionControls(_actions(changed), key="demo"), target=DISCORD_V2_DPY27, session=session)
    assert _visible_action_keys(result) == {f"action.{index}" for index in range(changed)}


def test_reordering_actions_preserves_every_control() -> None:
    session = PresentationState()
    actions = _actions(36)
    first = plan(ActionControls(actions, key="demo"), target=DISCORD_V2_DPY27, session=session)
    session.apply_updates(first.session_updates)
    result = plan(ActionControls(tuple(reversed(actions)), key="demo"), target=DISCORD_V2_DPY27, session=session)
    assert _visible_action_keys(result) == {f"action.{index}" for index in range(36)}


def test_large_action_groups_reuse_the_committed_allocation_for_page_turns() -> None:
    session = PresentationState()
    document = ActionControls(_actions(76), key="demo")
    first = plan(document, target=DISCORD_V2_DPY27, session=session)
    session.apply_updates(first.session_updates)
    assert first.scene.pagers[0].pages is not None
    assert first.scene.pagers[0].pages > 1
    session.move_cursor(first.scene.pagers[0].key, PagePosition(page=1))
    second = plan(document, target=DISCORD_V2_DPY27, session=session)
    assert retained_allocation(second) is retained_allocation(first)
    assert second.scene.pagers[0].page == 1


def test_search_budget_exhaustion_reports_the_best_incumbent() -> None:
    document = (truncate(Paragraph("x" * 5000)), ActionControls(_actions(5), key="demo"))

    with pytest.raises(CompositionSearchExhaustedError):
        plan(document, target=DISCORD_V2_DPY27, search_budget=1)

    # Shared budgets charge discovery and certification as well as candidate selection.
    result = plan(document, target=DISCORD_V2_DPY27, search_budget=100_000)

    assert result.certificate is CertificateScope.FAMILY
    assert result.report.search is not None
    assert result.report.search.completion == SearchCompletion.EXHAUSTED
    assert not result.report.search.optimal
    assert result.metrics.work_used <= 100_000
    assert any(event.message == "Shortening" for event in result.report.events)
    labels: set[str] = set()
    for node in result.scene.expect_body(discord_scene.ComponentsV2).children:
        if isinstance(node, discord_scene.Select):
            labels.update(option.label for option in node.options)
            assert node.action in result.bindings
        elif isinstance(node, discord_scene.Row):
            for button in node.items:
                assert isinstance(button, discord_scene.Button)
                labels.add(button.label or "")
                assert button.action in result.bindings
    assert labels == {f"Action {index + 1}" for index in range(5)}


def test_a_complete_search_reports_its_shared_work_budget() -> None:
    result = plan(ActionControls(_actions(5), key="demo"), target=DISCORD_V2_DPY27, search_budget=50_000)
    assert result.report.search is not None
    assert result.report.search.completion is SearchCompletion.COMPLETE
    assert result.report.search.optimal
    assert result.metrics.work_used <= 50_000


def _texts(result: PlanResult[discord_scene.ComponentsV2]) -> set[str]:
    return {match.node.content for match in query(result.scene, select(discord_scene.Text)).all()}


def test_an_unopened_branch_leaves_no_trace_of_itself() -> None:
    """A hidden branch is not lowered at all, so it cannot stage anything on the way past."""
    hidden = Stack(
        (
            ActionControls(_actions(3), key="hidden-actions"),
            List(tuple(ListItem(str(index), f"hidden {index}") for index in range(40)), key="hidden-list"),
            Download(
                "hidden-download",
                "Hidden",
                Asset("hidden", "hidden.txt", "text/plain", InlineAsset(b"x")),
            ),
        )
    )
    session = PresentationState()

    result = plan(fallback(Paragraph("visible"), hidden), target=DISCORD_V2_DPY27, session=session)

    assert _texts(result) == {"visible"}
    assert not result.scene.pagers
    assert not result.scene.assets
    assert not result.bindings
    assert not any("hidden" in event.path for event in result.report.events)
    assert all("hidden" not in getattr(update, "key", "") for update in result.session_updates)


def test_opening_a_fallback_abandons_the_decisions_under_the_old_branch() -> None:
    """Selected effects and bindings belong only to the active replacement branches."""
    inner = fallback(
        Stack(tuple(Paragraph(f"inner primary {index}") for index in range(8))),
        ActionControls(_actions(5), key="inner-actions"),
    )
    document = (
        *(Paragraph(f"component {index}") for index in range(33)),
        fallback(
            Stack(
                (
                    ActionControls(_actions(5), key="outer-actions"),
                    *(Paragraph(f"outer {index}") for index in range(10)),
                )
            ),
            inner,
        ),
    )

    result = plan(document, target=DISCORD_V2_DPY27)  # pyrefly: ignore[bad-argument-type]
    rendered = _texts(result)

    assert result.report.search is not None
    assert isinstance(retained_allocation(result), AllocationSnapshot)
    assert not any("outer-actions" in identity.path for identity, _ in result.report.selected_offers)
    assert "outer 0" not in rendered
    assert "inner primary 0" not in rendered
    replacements = [event for event in result.report.events if event.message == "Replacement"]
    assert replacements
    assert any("@fallback-1" in event.path for event in replacements)


@pytest.mark.parametrize("ladder_priority", [0, 1])
def test_a_strategy_and_a_ladder_rung_are_weighed_against_each_other(ladder_priority: int) -> None:
    """Both compact text with buttons and rich text with a grouped select fit."""
    document = (
        *(Paragraph(f"component {index}") for index in range(33)),
        _text_variants(
            Panel((Text("rich", overflow=Never()), Text("detail", overflow=Never()))),
            Text("compact", overflow=Never()),
            priority=ladder_priority,
        ),
        ActionControls(_actions(5), key="demo"),
    )

    result = plan(document, target=DISCORD_V2_DPY27)
    rendered = _texts(result)
    controls = result.scene.expect_body(discord_scene.ComponentsV2).children[-1]

    if ladder_priority:
        assert {"rich", "detail"} <= rendered
        assert isinstance(controls, discord_scene.Select)
    else:
        assert "compact" in rendered
        assert isinstance(controls, discord_scene.Row)
    assert _visible_action_keys(result) == {f"action.{index}" for index in range(5)}
    assert not result.report.events


def test_capability_filtering_keeps_rung_selection_stable() -> None:
    """Unsupported rungs are removed before search, so the survivors number from zero."""
    ladder = _text_variants(Text("needs an extension"), Panel((Text("rich"), Text("detail"))), Text("compact"))
    ladder = replace(
        ladder, variants=(replace(ladder.variants[0], requires=frozenset({"target.absent"})), *ladder.variants[1:])
    )
    document = (*(Paragraph(f"component {index}") for index in range(34)), ladder)

    result = plan(document, target=DISCORD_V2_DPY27)
    rendered = _texts(result)
    panels = [
        node
        for node in result.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Panel)
    ]

    assert {"rich", "detail"} <= rendered
    assert "compact" not in rendered
    assert len(panels) == 1
