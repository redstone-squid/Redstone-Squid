"""Discord Actions adaptation, routing, and sticky presentation state."""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from squid_ui import fallback
from squid_ui.authoring.semantic import (
    Action,
    Actions,
    ControlOverflow,
    Flexibility,
    Paragraph,
    Press,
    Stack,
)
from squid_ui.ext.discord import DISCORD_V2_DPY27
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.interactions import ActionEvent, ActionMode
from squid_ui.interactions.commands import CommandPolicy
from squid_ui.planning import plan
from squid_ui.planning.allocation import AllocationSnapshot
from squid_ui.planning.allocation_policy import SearchCompletion
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.errors import CompositionSearchExhaustedError
from squid_ui.planning.result import PlanResult
from squid_ui.runtime import PresentationState
from squid_ui.selectors import query, select
from tests.support.planning import retained_allocation


async def _act(event: ActionEvent) -> None: ...


def _actions(count: int, *, handler: Callable[[ActionEvent], Awaitable[None]] = _act) -> tuple[Action, ...]:
    return tuple(Action(f"action.{index}", f"Action {index + 1}", Press(handler)) for index in range(count))


def _visible_action_keys(result: Any) -> set[str]:
    allocation = retained_allocation(result)
    source = allocation.source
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
    result = plan(Actions(_actions(36), key="demo"), target=DISCORD_V2_DPY27)
    assert _visible_action_keys(result) == {f"action.{index}" for index in range(36)}
    assert result.report.search is not None
    assert result.report.search.completion in (SearchCompletion.COMPLETE, SearchCompletion.EXHAUSTED)


def test_grouped_route_keeps_the_selected_actions_policy_and_handler() -> None:
    action = Action("read", "Read", Press(_act, CommandPolicy(ActionMode.PARALLEL_READ)))
    result = plan(Actions((action,), key="demo", overflow=ControlOverflow.MENU_FIRST), target=DISCORD_V2_DPY27)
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


def test_inactive_fallbacks_do_not_replace_the_primary_or_publish_effects() -> None:
    session = PresentationState()
    inactive = Stack(tuple(Actions(_actions(1), key=f"inactive-{index}") for index in range(9)))
    document = (
        *(Paragraph(f"component {index}") for index in range(35)),
        fallback(Paragraph("primary"), inactive),
        Actions(_actions(5), key="visible", flexibility=Flexibility.STABLE),
    )

    result = plan(document, target=DISCORD_V2_DPY27, session=session)

    assert any(
        isinstance(node, discord_scene.Select) for node in result.scene.expect_body(discord_scene.ComponentsV2).children
    )
    assert "primary" in _texts(result)
    assert not any(event.code == "composition.effect" for event in result.report.events)


def test_reordering_actions_preserves_every_control() -> None:
    session = PresentationState()
    actions = _actions(36)
    first = plan(Actions(actions, key="demo"), target=DISCORD_V2_DPY27, session=session)
    session.apply_updates(first.session_updates)
    result = plan(Actions(tuple(reversed(actions)), key="demo"), target=DISCORD_V2_DPY27, session=session)
    assert _visible_action_keys(result) == {f"action.{index}" for index in range(36)}


def test_search_budget_exhaustion_reports_the_best_incumbent() -> None:
    document = (Paragraph("x" * 5000).truncate(), Actions(_actions(5), key="demo"))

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


def _texts(result: PlanResult[discord_scene.ComponentsV2]) -> set[str]:
    return {match.node.content for match in query(result.scene, select(discord_scene.Text)).all()}
