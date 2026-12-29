"""Page projections reuse work only within the same callback generation."""

import gc
import weakref
from collections.abc import Mapping
from dataclasses import replace

import pytest

import squid_ui as ui
from squid_ui import testing
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.interactions import PressHandler
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.action_projection import ActionSlot, BoundAllocation, ControlTable, DetachedPage
from squid_ui.planning.allocation import RegionPages
from squid_ui.planning.request import PlanRequest
from squid_ui.planning.result import PlanResult
from squid_ui.planning.target import AdapterProfile
from squid_ui.presentation_state import PresentationState
from tests.support.planning import retained_allocation

TARGET = components_v2_target(AdapterProfile(DiscordAdapter, "projection", ">=1"))
REGION = OccurrenceId(("root", "r"))
OPTIONS = CompositionOptions(automatic=True, partitions={REGION: (1, 2)})
REQUEST = PlanRequest(target=TARGET)


async def ignored(event: ui.PressEvent) -> None:
    pass


async def page_changed(event: ui.PageEvent) -> None:
    pass


def controls(handler: PressHandler) -> ControlTable:
    return ControlTable({"open": ui.action("Open", handler, key="open")}, {})


def document(
    handler: PressHandler, page: int = 0, *, display: ui.semantic.ControlOverflow = ui.semantic.ControlOverflow.MENU
) -> ui.Document:
    return ui.Document(
        (
            ui.paginated(
                ui.actions(ui.action("Open", handler, key="open"), key="actions", overflow=display),
                ui.paragraph("Second", key="second"),
                key="r",
                title="Region",
                page=page,
                on_change=page_changed,
            ),
        )
    )


async def test_page_revisits_keep_projection_but_new_handlers_start_a_fresh_cache() -> None:
    calls: list[str] = []

    async def first(event: ui.PressEvent) -> None:
        calls.append("first")

    async def second(event: ui.PressEvent) -> None:
        calls.append("second")

    session = PresentationState()
    initial = plan(document(ignored), target=TARGET, session=session, composition=OPTIONS)
    session.apply_updates(initial.session_updates)
    current = plan(document(first), target=TARGET, session=session, composition=OPTIONS)
    session.apply_updates(current.session_updates)
    allocation = retained_allocation(current)
    assert isinstance(allocation, BoundAllocation)
    page = allocation.select({REGION: 0})
    allocation.select({REGION: 1})
    assert allocation.select({REGION: -1}) is page  # Clamping selects the same certified output.
    assert allocation.cache_snapshot().entries == 2
    assert allocation.cache_snapshot().hits >= 2

    turned = plan(document(first, page=1), target=TARGET, session=session, composition=OPTIONS)
    assert retained_allocation(turned) is allocation
    session.apply_updates(turned.session_updates)
    updated = plan(document(second), target=TARGET, session=session, composition=OPTIONS)
    updated_allocation = retained_allocation(updated)
    assert isinstance(updated_allocation, BoundAllocation)
    assert updated_allocation is not allocation
    assert updated_allocation.identity == allocation.identity
    assert updated_allocation.source is allocation.source  # Existing slots need no further detachment.
    assert updated_allocation.cache_snapshot().entries == 1
    await updated.bindings["open"].handler(testing.press_event())
    await page.bindings["open"].handler(testing.press_event())
    assert calls == ["second", "first"]


class Outputs:
    """Small allocation fixture with distinct immutable outputs and clamped selection."""

    identity = "fixture"
    regions: Mapping[OccurrenceId, RegionPages] = {}

    def __init__(self, result: PlanResult[discord_scene.ComponentsV2]) -> None:
        self.outputs = tuple(DetachedPage.detach(replace(result), controls(ignored)) for _ in range(3))

    def visible(self, coordinates: Mapping[OccurrenceId, int]) -> Mapping[OccurrenceId, int]:
        return {REGION: max(0, min(2, coordinates.get(REGION, 0)))}

    def select(self, coordinates: Mapping[OccurrenceId, int] | None = None) -> DetachedPage[discord_scene.ComponentsV2]:
        return self.outputs[self.visible(coordinates or {})[REGION]]


def test_projection_lru_evicts_and_recomputes_without_mutating_source() -> None:
    original = plan(ui.actions(ui.action("Open", ignored, key="open"), key="actions", overflow="menu"), target=TARGET)
    source = Outputs(original)
    allocation = BoundAllocation(source, controls(ignored), REQUEST, capacity=2)
    first = allocation.select({REGION: 0})
    second = allocation.select({REGION: 1})
    assert allocation.select({REGION: 0}) is first
    allocation.select({REGION: 2})
    assert allocation.cache_snapshot().evictions == 1
    assert allocation.select({REGION: 1}) is not second
    assert allocation.cache_snapshot().entries == 2
    assert allocation.cache_snapshot().evictions == 2
    assert source.select({REGION: 0}).slots["open"] == ActionSlot("open")
    assert "open" not in source.select({REGION: 0}).result.bindings


@pytest.mark.parametrize("display", [ui.semantic.ControlOverflow.WRAP, ui.semantic.ControlOverflow.MENU_FIRST])
async def test_reused_layout_releases_superseded_callback_receivers(display: ui.semantic.ControlOverflow) -> None:
    class Receiver:
        def __init__(self, name: str) -> None:
            self.name = name

        async def handle(self, event: ui.PressEvent) -> None:
            calls.append(self.name)

    calls: list[str] = []
    session = PresentationState()
    original = Receiver("old")
    reference = weakref.ref(original)
    initial = plan(document(original.handle, display=display), target=TARGET, session=session, composition=OPTIONS)
    session.apply_updates(initial.session_updates)
    replacement = Receiver("new")
    candidate = plan(document(replacement.handle, display=display), target=TARGET, session=session, composition=OPTIONS)
    # An undelivered candidate cannot retire the displayed generation.
    del original
    gc.collect()
    assert reference() is not None
    initial_binding = next(
        binding for key, binding in initial.bindings.items() if not key.endswith((".next", ".previous"))
    )
    event = testing.selection_event("open") if initial_binding.routes else testing.press_event()
    await initial_binding.handler(event)
    del initial_binding
    session.apply_updates(candidate.session_updates)
    del initial
    gc.collect()
    assert reference() is None
    binding = next(binding for key, binding in candidate.bindings.items() if not key.endswith((".next", ".previous")))
    await binding.handler(event)
    assert calls == ["old", "new"]
