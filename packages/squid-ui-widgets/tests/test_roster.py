"""Roster allocation, and the roster widget across targets."""

from datetime import UTC, datetime, timedelta
from typing import Any, cast, override

import pytest

import squid_ui as sl
import squid_ui.ext.discord
import squid_ui.ext.html
import squid_ui.ext.slack
import squid_ui_widgets as sp
from squid_ui import scene
from squid_ui.chrome import Chrome
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import ComponentsV2Target, DiscordAdapter
from squid_ui.ext.html import scene as html_scene
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.planning import CompositionOptions, OccurrenceId, PlanResult, plan
from squid_ui.planning.adapter import AdapterProfile
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.composition_search import CompositionInfeasibleError, CompositionUnsupportedError
from squid_ui.planning.target import Target
from squid_ui.presentation_state import PresentationState
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.selectors import query, select
from tests.support.planning import retained_allocation

DISCORD = AdapterProfile(DiscordAdapter, "roster.discord", "1")
SLACK = AdapterProfile(SlackAdapter, "roster.slack", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(DISCORD),
    classic_target(DISCORD),
    squid_ui.ext.html.target(),
    squid_ui.ext.slack.message_target(adapter=SLACK),
    squid_ui.ext.slack.home_target(adapter=SLACK),
]
CHROME = Chrome(slot_count=lambda count, capacity: f"Seats {count}/{capacity}", full="No seats", waitlist="Queue")
SLOTS = (
    sp.RosterSlot("tank", "Tank", capacity=1),
    sp.RosterSlot("healer", "Healer", capacity=1, tone=sl.Tone.SUCCESS),
)


def _entry(actor: str, slot: str, minute: int | None) -> sp.RosterEntry:
    joined_at = None if minute is None else datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=minute)
    return sp.RosterEntry(actor, actor.title(), slot, joined_at)


def test_allocation_is_fifo_and_promotion_follows_from_reallocation() -> None:
    alice = _entry("alice", "tank", 0)
    bob = _entry("bob", "tank", 1)
    undated = _entry("charlie", "tank", None)

    placement = sp.place_roster((undated, bob, alice), SLOTS)

    assert placement.group("tank").members == (alice,)
    assert placement.waitlist == (bob, undated)
    assert placement.status("alice") is sp.RosterStatus.SEATED
    assert placement.status("bob") is sp.RosterStatus.WAITLISTED
    assert sp.place_roster((bob, undated), SLOTS).group("tank").members == (bob,)


def test_reject_overflow_is_retained_as_an_explicit_outcome() -> None:
    alice = _entry("alice", "tank", 0)
    bob = _entry("bob", "tank", 1)

    placement = sp.place_roster(
        (alice, bob),
        SLOTS,
        overflow=sp.RosterOverflow.REJECT,
    )

    assert placement.waitlist == ()
    assert placement.rejected == (bob,)
    assert placement.status("bob") is sp.RosterStatus.REJECTED


@pytest.mark.parametrize(
    ("entries", "slots", "message"),
    [
        ((_entry("alice", "missing", 0),), SLOTS, "unknown slot"),
        ((_entry("alice", "tank", 0), _entry("alice", "healer", 1)), SLOTS, "only once"),
        ((), (SLOTS[0], SLOTS[0]), "keys must be unique"),
    ],
)
def test_allocation_rejects_invalid_ledgers(entries, slots, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        sp.place_roster(entries, slots)


async def _join(slot: str, event: sl.PressEvent) -> None:
    pytest.fail("planning invoked a join handler")


def _wire(result: PlanResult[Any]) -> str:
    if isinstance(result.scene.body, html_scene.HtmlBody):
        return squid_ui.ext.html.Renderer().draw(result.scene, plan=result)
    return scene.Codec.dumps(result.scene)


def test_roster_renders_routed_slots() -> None:
    placement = sp.place_roster(
        (_entry("alice", "tank", 0), _entry("bob", "tank", 1)),
        SLOTS,
        overflow=sp.RosterOverflow.REJECT,
    )
    node = sp.roster(placement, key="raid", routes={"tank": "raid:tank", "healer": "raid:healer"}, chrome=CHROME)
    result = plan(node, target=squid_ui.ext.discord.DISCORD_V2_DPY27)
    text = [match.node.content for match in query(result.scene, select(discord_scene.Text)).all()]
    buttons = [match.node for match in query(result.scene, select(discord_scene.RoutedButton)).all()]

    assert "## Tank — Seats 1/1" in text
    assert "No seats" in text
    assert [button.route_id for button in buttons] == ["raid:tank", "raid:healer"]


async def test_mounted_roster_delivers_the_slot_key() -> None:
    seen: list[str] = []

    async def join(slot: str, _event: sl.PressEvent) -> None:
        seen.append(slot)

    result = plan(
        sp.roster(sp.place_roster((), SLOTS), key="raid", on_join=join),
        target=squid_ui.ext.discord.DISCORD_V2_DPY27,
    )
    button = query(result.scene, select(discord_scene.Button)).all()[1].node
    await result.bindings[button.action].handler(
        sl.PressEvent(sl.interactions.Actor("7"), cast(sl.interactions.ActionResponder, object()), context=None)
    )

    assert seen == ["healer"]


def test_roster_validates_dispatch_modes_and_namespaces_its_controls() -> None:
    placement = sp.place_roster((), SLOTS)

    with pytest.raises(ValueError, match="on_join or routes"):
        sp.roster(placement, key="raid", on_join=_join, routes={})
    with pytest.raises(ValueError, match="exactly one route"):
        sp.roster(placement, key="raid", routes={"tank": "raid:tank"})

    class Child(sl.Component[ComponentsV2Target]):
        @override
        def render(self):
            return sp.roster(placement, key="raid", on_join=_join)

    class Parent(sl.Component[ComponentsV2Target]):
        def __init__(self) -> None:
            self.child = Child()

        @override
        def render(self):
            return self.child.keyed("child")

    result = plan(render_component_tree(Parent()).nodes[0], target=squid_ui.ext.discord.DISCORD_V2_DPY27)
    assert {"child.raid.tank", "child.raid.healer"} <= set(result.bindings)


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_roster_pages_repeat_localized_slot_context_and_join_controls(target: Target[Any, Any, Any, Any]) -> None:
    members = tuple(sp.RosterEntry(str(index), f"Member {index}", "tank") for index in range(4))
    placement = sp.place_roster(members, (sp.RosterSlot("tank", "Tank", capacity=8),))
    node = sl.paginated(sp.roster(placement, key="raid", on_join=_join, chrome=CHROME), key="r", title="R")
    identity = OccurrenceId(("root", "r"))
    result = plan(
        node,
        target=target,
        strict=True,
        composition=CompositionOptions(automatic=True, partitions={identity: (2, 4)}),
    )
    assert result.certificate is CertificateScope.FAMILY
    assert len(retained_allocation(result).regions) == 1
    for index in range(2):
        page = result.for_page({identity: index})
        wire = _wire(page)
        assert "Tank — Seats 4/8" in wire
        assert f"Member {index * 2}" in wire and f"Member {index * 2 + 1}" in wire
        assert f"Member {(1 - index) * 2}" not in wire
        assert "raid.tank" in page.bindings
        assert not page.report.events


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_roster_waitlist_is_visible_without_changing_join_availability(target: Target[Any, Any, Any, Any]) -> None:
    placement = sp.place_roster(
        (sp.RosterEntry("a", "Alice", "tank"), sp.RosterEntry("b", "Bob", "tank")),
        (sp.RosterSlot("tank", "Tank", capacity=1),),
    )
    result = plan(sp.roster(placement, key="raid", on_join=_join, chrome=CHROME), target=target)
    assert result.certificate is CertificateScope.FAMILY
    wire = _wire(result)
    assert "Tank — Seats 1/1" in wire and "Queue" in wire and "Alice" in wire and "Bob" in wire
    assert "No seats" not in wire
    assert "raid.tank" in result.bindings
    hidden = plan(sp.roster(placement, key="raid", on_join=_join, show_waitlist=False), target=target)
    assert "Bob" not in _wire(hidden)


@pytest.mark.parametrize("target", TARGETS[:3], ids=lambda target: target.id)
def test_full_rejecting_slots_disable_join_without_discarding_slot_counts(target: Target[Any, Any, Any, Any]) -> None:
    placement = sp.place_roster(
        (sp.RosterEntry("a", "Alice", "tank"),),
        (sp.RosterSlot("tank", "Tank", capacity=1),),
        overflow=sp.RosterOverflow.REJECT,
    )
    wire = _wire(plan(sp.roster(placement, key="raid", on_join=_join, chrome=CHROME), target=target))
    assert "No seats" in wire and "Seats 1/1" in wire
    assert "disabled" in wire if target is TARGETS[2] else '"disabled":true' in wire.replace(" ", "")


@pytest.mark.parametrize("target", TARGETS[3:], ids=lambda target: target.id)
def test_locked_roster_reports_slack_disabled_control_capability(target: Target[Any, Any, Any, Any]) -> None:
    node = sp.roster(sp.place_roster((), (sp.RosterSlot("tank", "Tank"),)), key="raid", on_join=_join, locked=True)
    with pytest.raises(CompositionUnsupportedError):
        plan(sl.paginated(node, key="r", title="R"), target=target)


def test_roster_spill_counts_omitted_members_and_keeps_the_join_control() -> None:
    placement = sp.place_roster(
        tuple(sp.RosterEntry(str(index), "Member " + "x" * 30, "tank") for index in range(3)),
        (sp.RosterSlot("tank", "Tank"),),
    )
    node = sp.roster(placement, key="raid", on_join=_join)
    target = components_v2_target(DISCORD, limits=V2Limits(total_text=50))
    result = plan(node, target=target)
    assert result.certificate is CertificateScope.FAMILY
    assert "raid.tank" in result.bindings
    assert any(event.message == "Omission" for event in result.report.events)
    with pytest.raises(CompositionInfeasibleError):
        plan(node, target=target, strict=True)


def test_roster_membership_and_availability_changes_invalidate_reuse() -> None:
    session = PresentationState()
    placement = sp.place_roster((), (sp.RosterSlot("tank", "Tank"),))
    first = plan(sp.roster(placement, key="raid", on_join=_join), target=TARGETS[0], session=session)
    session.apply_updates(first.session_updates)
    again = plan(sp.roster(placement, key="raid", on_join=_join), target=TARGETS[0], session=session)
    # A rebuilt roster carries fresh join callbacks: they are rebound onto the retained pages.
    assert retained_allocation(again).identity == retained_allocation(first).identity
    locked = plan(sp.roster(placement, key="raid", on_join=_join, locked=True), target=TARGETS[0], session=session)
    assert retained_allocation(locked).identity != retained_allocation(first).identity
