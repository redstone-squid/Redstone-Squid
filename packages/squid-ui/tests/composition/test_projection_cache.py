"""Page projections reuse work only within the same callback generation."""

import gc
import weakref
from collections.abc import Mapping
from dataclasses import replace
from hashlib import sha256
from unittest.mock import patch

import pytest

import squid_ui as sl
from squid_ui import testing
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.interactions import ActionBinding, ActionEvent, ActionMode, BusySpec, PressHandler
from squid_ui.interactions.forms import FormBinding, FormSpec, SubmitEvent, TextField
from squid_ui.interactions.guards import ADMIT, GuardDecision, GuardLedger
from squid_ui.interactions.handlers import FrontendHandler
from squid_ui.planning import CompositionOptions, OccurrenceId, composition_state, plan
from squid_ui.planning.action_projection import ActionGroupSlot, ActionSlot, BoundAllocation, ControlTable, DetachedPage
from squid_ui.planning.allocation import AllocationSnapshot, CertifiedPage, RegionPages
from squid_ui.planning.request import PlanRequest
from squid_ui.planning.resources import EMPTY_COST, ResourceIdentity
from squid_ui.planning.result import PlanResult
from squid_ui.planning.target import AdapterProfile
from squid_ui.presentation_state import PresentationState
from squid_ui.runtime.histories import History
from tests.support.planning import retained_allocation

TARGET = components_v2_target(AdapterProfile(DiscordAdapter, "projection", ">=1"))
REGION = OccurrenceId(("root", "r"))
OPTIONS = CompositionOptions(automatic=True, partitions={REGION: (1, 2)})
REQUEST = PlanRequest(target=TARGET)


async def ignored(event: sl.PressEvent) -> None:
    pass


async def page_changed(event: sl.PageEvent) -> None:
    pass


def controls(handler: PressHandler) -> ControlTable:
    return ControlTable({"open": sl.action("Open", handler, key="open")}, {})


def document(
    handler: PressHandler, page: int = 0, *, display: sl.semantic.ControlOverflow = sl.semantic.ControlOverflow.MENU
) -> sl.Document:
    return sl.Document(
        (
            sl.paginated(
                sl.actions(sl.action("Open", handler, key="open"), key="actions", overflow=display),
                sl.paragraph("Second", key="second"),
                key="r",
                title="Region",
                page=page,
                on_change=page_changed,
            ),
        )
    )


def test_only_requested_page_fingerprints_serialize_scenes() -> None:
    dumps = sl.scene.Codec.dumps
    with patch.object(sl.scene.Codec, "dumps", wraps=dumps) as encode:
        first = plan(document(ignored), target=TARGET, composition=OPTIONS)
        second = first.for_page({REGION: 1})
        assert encode.call_count == 0
        for result in (first, second):
            expected = sha256(dumps(result.scene).encode()).hexdigest()
            assert result.report.scene_fingerprint == expected
            assert result.report.scene_fingerprint == expected
        assert first.report.scene_fingerprint != second.report.scene_fingerprint
        assert encode.call_count == 2


async def test_page_revisits_keep_projection_but_new_handlers_start_a_fresh_cache() -> None:
    calls: list[str] = []

    async def first(event: sl.PressEvent) -> None:
        calls.append("first")

    async def second(event: sl.PressEvent) -> None:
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
    original = plan(sl.actions(sl.action("Open", ignored, key="open"), key="actions", overflow="menu"), target=TARGET)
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


def test_failed_binding_does_not_cache_a_projection() -> None:
    original = plan(sl.actions(sl.action("Open", ignored, key="open"), key="actions", overflow="menu"), target=TARGET)
    source = Outputs(original)
    allocation = BoundAllocation(source, controls(FrontendHandler("different", ignored)), REQUEST)
    for _ in range(2):
        with pytest.raises(TypeError, match="cannot be bound"):
            allocation.select()
    assert allocation.cache_snapshot().entries == 0
    assert allocation.cache_snapshot().misses == 2


def test_rebinding_prepares_the_authored_snapshot_once() -> None:
    async def changed(event: sl.PressEvent) -> None:
        pass

    session = PresentationState()
    first = plan(document(ignored), target=TARGET, session=session, composition=OPTIONS)
    session.apply_updates(first.session_updates)
    with (
        patch.object(composition_state, "semantic_graph", wraps=composition_state.semantic_graph) as graph,
        patch.object(
            composition_state, "stable_fingerprint", wraps=composition_state.stable_fingerprint
        ) as fingerprint,
    ):
        current_document = document(changed)
        current = plan(current_document, target=TARGET, session=session, composition=OPTIONS)
        assert graph.call_count == 1
        assert fingerprint.call_count == 2  # One Document and one region content fingerprint.
        session.apply_updates(current.session_updates)
        retained = session.retained_composition
        assert retained is not None
        current.for_page({REGION: 1})
        replay = plan(current_document, target=TARGET, session=session, composition=OPTIONS)
        assert graph.call_count == 1
        assert fingerprint.call_count == 2  # One Document and one region content fingerprint.
        assert retained_allocation(replay) is retained_allocation(current)
        assert session.retained_composition is retained


@pytest.mark.parametrize("display", [sl.semantic.ControlOverflow.WRAP, sl.semantic.ControlOverflow.MENU_FIRST])
async def test_reused_layout_releases_superseded_callback_receivers(display: sl.semantic.ControlOverflow) -> None:
    class Receiver:
        def __init__(self, name: str) -> None:
            self.name = name

        async def handle(self, event: sl.PressEvent) -> None:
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
    initial_binding = next(binding for key, binding in initial.bindings.items() if not key.startswith("__cursor"))
    event = testing.selection_event("open") if initial_binding.routes else testing.press_event()
    await initial_binding.handler(event)
    del initial_binding
    session.apply_updates(candidate.session_updates)
    del initial
    gc.collect()
    assert reference() is None
    binding = next(binding for key, binding in candidate.bindings.items() if not key.startswith("__cursor"))
    await binding.handler(event)
    assert calls == ["old", "new"]


async def test_grouped_callbacks_with_repeated_local_keys_keep_their_scope() -> None:
    called: list[str] = []

    def grouped(version: str) -> sl.Document:
        def group(name: str) -> sl.semantic.Actions:
            async def handler(event: sl.PressEvent) -> None:
                called.append(f"{version}:{name}")

            return sl.actions(
                sl.action("Run", handler, key="run"), key=name, overflow=sl.semantic.ControlOverflow.MENU_FIRST
            )

        return sl.Document((group("left"), group("right")))

    session = PresentationState()
    initial = plan(grouped("old"), target=TARGET, session=session)
    session.apply_updates(initial.session_updates)
    current = plan(grouped("new"), target=TARGET, session=session)
    assert current.metrics.target_evaluations == 0
    assert len(current.bindings) == 2
    for binding in current.bindings.values():
        assert "run" in binding.routes
        await binding.handler(testing.selection_event("run"))
        routed = binding.routed(("run",))
        assert routed is not None and routed.key == "run"
        await routed.handler(testing.selection_event("run"))
    assert sorted(called) == ["new:left", "new:left", "new:right", "new:right"]


def test_detached_allocation_preserves_nested_coordinate_selection() -> None:
    outer = OccurrenceId(("outer",))
    inner = OccurrenceId(("outer", "inner"))
    regions = {
        identity: RegionPages(str(identity), (1, 2), (frozenset(), frozenset()), EMPTY_COST)
        for identity in (outer, inner)
    }
    snapshot = AllocationSnapshot(
        "certificate",
        regions,
        (
            CertifiedPage(((outer, 0),), "outer-only"),
            CertifiedPage(((outer, 1), (inner, 0)), "inner-first"),
            CertifiedPage(((outer, 1), (inner, 1)), "inner-last"),
        ),
    )
    assert snapshot.select({outer: -3, inner: 1}) == "outer-only"
    assert snapshot.visible({outer: 0, inner: 1}) == {outer: 0}
    assert snapshot.select({outer: 1}) == "inner-first"
    assert snapshot.select({outer: 99, inner: 99}) == "inner-last"
    assert snapshot.visible({outer: 99, inner: 99}) == {outer: 1, inner: 1}
    with pytest.raises(sl.LayoutInvariantError, match="unknown region"):
        snapshot.select({OccurrenceId(("unknown",)): 0})


async def test_initial_live_templates_do_not_retain_action_receivers() -> None:
    class Receiver:
        async def handle(self, event: sl.PressEvent) -> None:
            pass

    receiver = Receiver()
    reference = weakref.ref(receiver)
    session = PresentationState()
    result = plan(document(receiver.handle), target=TARGET, session=session, composition=OPTIONS)
    allocation = retained_allocation(result)
    assert isinstance(allocation, BoundAllocation)
    templates = allocation.source
    assert isinstance(templates, AllocationSnapshot)
    del allocation, result, receiver, session
    gc.collect()
    assert reference() is None
    slot = templates.select({REGION: 0}).slots["open"]
    assert isinstance(slot, ActionSlot)
    assert not callable(slot)
    assert not hasattr(slot, "handler")


async def test_live_templates_preserve_selected_fallback_handlers() -> None:
    calls: list[str] = []

    async def primary(event: sl.PressEvent) -> None:
        calls.append("primary")

    async def replacement(event: sl.PressEvent) -> None:
        calls.append("replacement")

    async def ordinary(event: sl.PressEvent) -> None:
        calls.append("ordinary")

    node = sl.Document(
        (
            sl.fallback(
                sl.actions(sl.action("Primary", primary, key="action"), key="actions", overflow="menu"),
                sl.actions(sl.action("Alternate", replacement, key="action"), key="actions", overflow="menu"),
            ),
            sl.actions(sl.action("Other", ordinary, key="other"), key="other-actions", overflow="menu"),
        )
    )
    options = CompositionOptions(automatic=True, selections={OccurrenceId(("root", "@0")): "fallback-1"})
    session = PresentationState()
    result = plan(node, target=TARGET, session=session, composition=options)
    allocation = retained_allocation(result)
    assert isinstance(allocation, BoundAllocation)
    assert set(allocation.controls.actions) == {"other"}
    for binding in result.bindings.values():
        await binding.handler(testing.press_event())
    assert sorted(calls) == ["ordinary", "replacement"]


@pytest.mark.parametrize("display", [sl.semantic.ControlOverflow.WRAP, sl.semantic.ControlOverflow.MENU_FIRST])
async def test_action_templates_release_live_dispatch_policy(display: sl.semantic.ControlOverflow) -> None:
    class Receiver:
        async def handle(self, event: sl.PressEvent) -> None:
            pass

        async def admit(self, event: ActionEvent, ledger: GuardLedger) -> GuardDecision:
            return ADMIT

    receiver = Receiver()
    history = History()
    receiver_ref, history_ref = weakref.ref(receiver), weakref.ref(history)
    busy = BusySpec(pending="Working")
    control = sl.action(
        "Run", receiver.handle, key="run", mode=ActionMode.REBASE, guard=receiver, record=history, busy=busy
    )
    session = PresentationState()
    result = plan(sl.actions(control, key="actions", overflow=display), target=TARGET, session=session)
    allocation = retained_allocation(result)
    assert isinstance(allocation, BoundAllocation)
    templates = allocation.source
    root = next(iter(result.bindings.values()))
    binding = root.routed(("run",))
    assert binding is not None
    assert binding.guard is receiver and binding.record is history and binding.busy is busy
    assert binding.mode == ActionMode.REBASE and binding.label == control.label
    await binding.handler(testing.press_event())
    del allocation, result, receiver, history, session, control, root, binding
    gc.collect()
    assert receiver_ref() is None
    assert history_ref() is None
    page = templates.select()
    assert not page.result.bindings
    assert all(isinstance(slot, ActionSlot | ActionGroupSlot) for slot in page.slots.values())


def test_projection_byte_limit_skips_oversized_entries() -> None:
    original = plan(sl.actions(sl.action("Open", ignored, key="open"), key="actions", overflow="menu"), target=TARGET)
    source = Outputs(original)
    allocation = BoundAllocation(source, controls(ignored), REQUEST, max_bytes=1)
    first = allocation.select()
    assert allocation.select() is not first
    assert allocation.cache_snapshot().entries == allocation.cache_snapshot().retained_bytes == 0
    measured = BoundAllocation(source, controls(ignored), REQUEST)
    measured.select()
    size = measured.cache_snapshot().retained_bytes
    bounded = BoundAllocation(source, controls(ignored), REQUEST, max_bytes=size)
    bounded.select({REGION: 0})
    bounded.select({REGION: 1})
    assert bounded.cache_snapshot().entries == 1
    assert bounded.cache_snapshot().evictions == 1
    assert bounded.cache_snapshot().retained_bytes <= size


def test_detached_page_keeps_forms_providers_and_unsupported_actions() -> None:
    class Owner:
        async def press(self, event: sl.PressEvent) -> None:
            pass

        async def submit(self, event: SubmitEvent) -> None:
            pass

    owner = Owner()
    form = FormBinding("form", FormSpec("Name", (TextField(key="name", label="Name"),), on_submit=owner.submit))
    original = plan(sl.paragraph("Hello"), target=TARGET)
    resource = ResourceIdentity("provider", "resource")
    original = replace(
        original,
        bindings={"unsupported": ActionBinding("unsupported", owner.press)},
        form_bindings={"form": form},
        resources={resource: owner},
    )
    page = DetachedPage.detach(original, controls(ignored))
    assert not page.slots
    bound = page.bind(controls(ignored), REQUEST)
    assert bound.bindings["unsupported"].handler == owner.press
    assert bound.form_bindings["form"] is form
    assert bound.resources[resource] is owner
