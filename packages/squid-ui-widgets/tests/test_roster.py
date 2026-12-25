"""Roster allocation, and the roster widget across targets."""

from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest

import squid_ui as ui
import squid_ui.ext.discord
import squid_ui.ext.html
import squid_ui.ext.slack
import squid_ui_widgets as widgets
from squid_ui.chrome import Chrome
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.planning import plan
from squid_ui.planning.target import AdapterProfile, Target
from squid_ui.presentation_state import PresentationState
from squid_ui.routing import RouteRef
from squid_ui.selectors import query, select
from tests.support.planning import retained_allocation

DISCORD = AdapterProfile(DiscordAdapter, "roster.discord", "1")
SLACK = AdapterProfile(SlackAdapter, "roster.slack", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(DISCORD),
    classic_target(DISCORD),
    squid_ui.ext.html.target(),
    squid_ui.ext.slack.message(adapter=SLACK),
    squid_ui.ext.slack.home(adapter=SLACK),
]
CHROME = Chrome(slot_count=lambda count, capacity: f"Seats {count}/{capacity}", full="No seats", waitlist="Queue")
SLOTS = (
    widgets.RosterSlot("tank", "Tank", capacity=1),
    widgets.RosterSlot("healer", "Healer", capacity=1, tone=ui.Tone.SUCCESS),
)


def _entry(actor: str, slot: str, minute: int | None) -> widgets.RosterEntry:
    joined_at = None if minute is None else datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=minute)
    return widgets.RosterEntry(actor, actor.title(), slot, joined_at)


def test_allocation_is_fifo_and_promotion_follows_from_reallocation() -> None:
    alice = _entry("alice", "tank", 0)
    bob = _entry("bob", "tank", 1)
    undated = _entry("charlie", "tank", None)

    placement = widgets.place_roster((undated, bob, alice), SLOTS)

    assert placement.group("tank").members == (alice,)
    assert placement.waitlist == (bob, undated)
    assert placement.status("alice") is widgets.RosterStatus.SEATED
    assert placement.status("bob") is widgets.RosterStatus.WAITLISTED
    assert widgets.place_roster((bob, undated), SLOTS).group("tank").members == (bob,)


def test_reject_overflow_is_retained_as_an_explicit_outcome() -> None:
    alice = _entry("alice", "tank", 0)
    bob = _entry("bob", "tank", 1)

    placement = widgets.place_roster(
        (alice, bob),
        SLOTS,
        overflow=widgets.RosterOverflow.REJECT,
    )

    assert placement.waitlist == ()
    assert placement.rejected == (bob,)
    assert placement.status("bob") is widgets.RosterStatus.REJECTED


async def _join(slot: str, event: ui.PressEvent) -> None:
    pytest.fail("planning invoked a join handler")


def test_roster_renders_routed_slots() -> None:
    placement = widgets.place_roster(
        (_entry("alice", "tank", 0), _entry("bob", "tank", 1)),
        SLOTS,
        overflow=widgets.RosterOverflow.REJECT,
    )
    node = widgets.Roster(
        placement=placement,
        key="raid",
        routes={"tank": RouteRef("raid:tank"), "healer": RouteRef("raid:healer")},
        chrome=CHROME,
    ).render()
    result = plan(node, target=squid_ui.ext.discord.DISCORD_V2_DPY27)
    text = [match.node.content for match in query(result.scene, select(discord_scene.Text)).all()]
    buttons = [match.node for match in query(result.scene, select(discord_scene.RoutedButton)).all()]

    assert "## Tank — Seats 1/1" in text
    assert "No seats" in text
    assert [button.route_id for button in buttons] == ["raid:tank", "raid:healer"]


async def test_mounted_roster_delivers_the_slot_key() -> None:
    seen: list[str] = []

    async def join(slot: str, _event: ui.PressEvent) -> None:
        seen.append(slot)

    result = plan(
        widgets.Roster(placement=widgets.place_roster((), SLOTS), key="raid", on_join=join).render(),
        target=squid_ui.ext.discord.DISCORD_V2_DPY27,
    )
    button = query(result.scene, select(discord_scene.Button)).all()[1].node
    await result.bindings[button.action].handler(
        ui.PressEvent(ui.interactions.Actor("7"), cast(ui.interactions.ActionResponder, object()), context=None)
    )

    assert seen == ["healer"]


def test_roster_membership_and_availability_changes_invalidate_reuse() -> None:
    session = PresentationState()
    placement = widgets.place_roster((), (widgets.RosterSlot("tank", "Tank"),))
    first = plan(
        widgets.Roster(placement=placement, key="raid", on_join=_join).render(), target=TARGETS[0], session=session
    )
    session.apply_updates(first.session_updates)
    again = plan(
        widgets.Roster(placement=placement, key="raid", on_join=_join).render(), target=TARGETS[0], session=session
    )
    # A rebuilt roster carries fresh join callbacks: they are rebound onto the retained pages.
    assert retained_allocation(again).identity == retained_allocation(first).identity
    locked = plan(
        widgets.Roster(placement=placement, key="raid", on_join=_join, locked=True).render(),
        target=TARGETS[0],
        session=session,
    )
    assert retained_allocation(locked).identity != retained_allocation(first).identity
