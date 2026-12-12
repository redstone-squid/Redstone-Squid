"""Structural hints never retain handlers or stand in for current certification."""

from dataclasses import dataclass, replace

import pytest

import squid_ui as sl
from squid_ui import testing
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.interactions.handlers import FrontendHandler, HandlerSet
from squid_ui.interactions.ownership import Controlled
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.caches import PartitionHintCache
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.identity import stable_fingerprint
from squid_ui.planning.pagination.materialized import TurnPage
from squid_ui.planning.pagination.navigation import default_nav
from squid_ui.planning.pagination.reuse import same_allocation_document
from squid_ui.planning.result import PlanReuse
from squid_ui.planning.target import AdapterProfile
from squid_ui.presentation_state import PresentationState
from squid_ui.scene.model import ActionMode
from tests.support.planning import retained_allocation

V2 = components_v2_target(AdapterProfile(DiscordAdapter, "reuse", ">=1"))
REGION = OccurrenceId(("root", "r"))
OPTIONS = CompositionOptions(automatic=True, partitions={REGION: (2, 4)})


def content() -> sl.semantic.Paginated:
    return sl.paginated(*(sl.paragraph(key, key=key) for key in "abcd"), key="r", title="R")


def test_allocation_comparison_preserves_container_invariants() -> None:
    @dataclass(frozen=True)
    class Nonempty(sl.semantic.Group):
        def __post_init__(self) -> None:
            if not self.children:
                raise ValueError("expected children")

    first = Nonempty((sl.paragraph("first"),), key="items")
    original = sl.Document((first,))
    assert same_allocation_document(original, sl.Document((replace(first),)))
    assert not same_allocation_document(original, sl.Document((replace(first, key="other"),)))
    assert not same_allocation_document(original, sl.Document((replace(first, children=(sl.paragraph("second"),)),)))


def test_partition_store_is_bounded_and_immutable() -> None:
    cache = PartitionHintCache(capacity=2)
    cuts = {REGION: (2, 4)}
    cache.remember_partitions("a", cuts)
    cuts.clear()
    cache.remember_partitions("b", {})
    assert cache.partition_hint("a") == {REGION: (2, 4)}
    cache.remember_partitions("c", {})
    assert cache.partition_hint("b") is None


def test_cross_owner_hint_rebuilds_callbacks() -> None:
    async def first(event: sl.PageEvent) -> None:
        pass

    async def second(event: sl.PageEvent) -> None:
        pass

    cache = PartitionHintCache()
    old = plan(
        replace(content(), page=Controlled(0, first)), target=V2, cache=cache, nav=default_nav, composition=OPTIONS
    )
    new = plan(
        replace(content(), page=Controlled(0, second)), target=V2, cache=cache, nav=default_nav, composition=OPTIONS
    )
    assert new.metrics.partition_hint
    assert new.metrics.target_evaluations > 0
    assert retained_allocation(new) is not retained_allocation(old)
    binding = new.bindings["__cursor_next.$/r"]
    assert isinstance(binding.handler, TurnPage)
    assert isinstance(binding.handler.commit.owner, sl.ownership.Controlled)
    assert binding.handler.commit.owner.on_change is second
    assert new.report.search is not None and new.report.search.optimal
    assert new.scene == old.scene


@pytest.mark.parametrize("cuts", [(1, 4), (5,), (4, 2), (0, 2, 4), ()])
def test_stale_hints_cannot_override_fixed_partitions(cuts: tuple[int, ...]) -> None:
    cache = PartitionHintCache()
    document = sl.Document((content(),))
    key = stable_fingerprint((document, replace(OPTIONS, pages={})))
    cache.remember_partitions(key, {REGION: cuts})
    result = plan(document, target=V2, cache=cache, composition=OPTIONS)
    assert result.metrics.partition_hint
    assert result.certificate is CertificateScope.FAMILY
    assert retained_allocation(result).regions[REGION].cuts == (2, 4)


def test_changed_limits_recertify_hint_and_content_misses() -> None:
    cache = PartitionHintCache()
    plan(content(), target=V2, cache=cache, composition=OPTIONS, nav=default_nav)
    with pytest.raises(sl.planning.CompositionInfeasibleError):
        plan(
            content(),
            target=replace(V2, limits=V2Limits(total_components=1)),
            cache=cache,
            composition=OPTIONS,
            nav=default_nav,
        )
    changed = replace(content(), title="Changed")
    result = plan(changed, target=V2, cache=cache, composition=OPTIONS)
    assert not result.metrics.partition_hint


def test_retained_metrics_describe_this_call_and_keep_certificate() -> None:
    session = PresentationState()
    result = plan(content(), target=V2, session=session, composition=OPTIONS)
    session.apply_updates(result.session_updates)
    for selected in (result.for_page({REGION: 1}), plan(content(), target=V2, session=session, composition=OPTIONS)):
        assert selected.metrics.reuse == PlanReuse.ALLOCATION
        assert selected.metrics.cache_hit
        assert selected.metrics.work_used == selected.metrics.target_evaluations == 0
        assert selected.metrics.generated_states == selected.metrics.certified_combinations == 0
        assert selected.report.search == result.report.search


def test_hint_search_remains_bounded() -> None:
    cache = PartitionHintCache()
    options = replace(OPTIONS, work_limit=1)
    document = sl.Document((content(),))
    cache.remember_partitions(stable_fingerprint((document, options)), {REGION: (2, 4)})
    with pytest.raises(sl.planning.CompositionSearchExhaustedError) as error:
        plan(document, target=V2, cache=cache, composition=options)
    assert error.value.diagnostics.work_used <= 1


def test_route_factory_external_state_is_fresh() -> None:
    prefix = "old"

    def route(page: int) -> str:
        return f"{prefix}:{page}"

    cache = PartitionHintCache()
    session = PresentationState()
    document = replace(content(), page=sl.RoutedPage(0, route))
    first = plan(document, target=V2, cache=cache, session=session, composition=OPTIONS, nav=default_nav)
    session.apply_updates(first.session_updates)
    prefix = "new"
    second = plan(document, target=V2, cache=cache, session=session, composition=OPTIONS, nav=default_nav)
    assert retained_allocation(second) is not retained_allocation(first)
    assert not second.metrics.partition_hint
    assert "new:" in sl.scene.Codec.dumps(second.scene)
    assert "old:" not in sl.scene.Codec.dumps(second.scene)


def test_hint_preserves_complete_search_winner() -> None:
    cache = PartitionHintCache()
    document = sl.Document((content(),))
    options = CompositionOptions(automatic=True)
    expected = plan(document, target=V2, composition=options)
    cache.remember_partitions(stable_fingerprint((document, options)), {REGION: (1, 2, 3, 4)})
    hinted = plan(document, target=V2, cache=cache, composition=options)
    assert hinted.report.search is not None and hinted.report.search.optimal
    assert retained_allocation(hinted).regions[REGION].cuts == retained_allocation(expected).regions[REGION].cuts
    assert hinted.scene == expected.scene


async def test_callback_only_render_reuses_certificate_and_refreshes_every_page() -> None:
    called: list[str] = []

    def document(version: str) -> sl.Document:
        async def handler(event: sl.PressEvent) -> None:
            called.append(version)

        return sl.Document(
            (
                sl.paginated(
                    *(
                        sl.actions(sl.action(key, handler, key=key), key=f"row-{key}", overflow="menu")
                        for key in "abcd"
                    ),
                    key="r",
                    title="R",
                ),
            )
        )

    session = PresentationState()
    first = plan(document("old"), target=V2, session=session, composition=OPTIONS)
    session.apply_updates(first.session_updates)
    current = plan(document("new"), target=V2, session=session, composition=OPTIONS)
    assert current.metrics.reuse == PlanReuse.ALLOCATION
    assert current.metrics.target_evaluations == 0
    assert retained_allocation(current).identity == retained_allocation(first).identity
    assert current.scene == first.scene
    for page in (0, 1):
        selected = current.for_page({REGION: page})
        for key, binding in selected.bindings.items():
            if key in "abcd":
                await binding.handler(testing.press_event())
    assert called == ["new"] * 4
    # Preparing a candidate must not mutate the committed generation's handlers.
    await first.bindings["a"].handler(testing.press_event())
    assert called[-1] == "old"


@pytest.mark.parametrize("change", ["label", "available", "mode"])
def test_action_display_and_policy_changes_recertify(change: str) -> None:
    async def handler(event: sl.PressEvent) -> None:
        pass

    action = sl.action("Action", handler, key="action")
    session = PresentationState()
    first = plan(sl.actions(action, key="actions", overflow="menu"), target=V2, session=session)
    session.apply_updates(first.session_updates)
    changed = (
        replace(action, label="Changed")
        if change == "label"
        else replace(action, available=False)
        if change == "available"
        else replace(action, mode=ActionMode.IMMEDIATE)
    )
    result = plan(sl.actions(changed, key="actions", overflow="menu"), target=V2, session=session)
    assert result.metrics.reuse == PlanReuse.MISS
    assert result.metrics.target_evaluations > 0


async def test_repeated_rebinding_keeps_control_identity_and_selects_frontend() -> None:
    called: list[str] = []

    async def original(event: sl.PressEvent) -> None:
        called.append("original")

    session = PresentationState()
    controls = sl.actions(
        sl.action("First", original, key="first"),
        sl.action("Second", original, key="second"),
        key="actions",
        overflow="menu",
    )
    initial = plan(controls, target=V2, session=session)
    session.apply_updates(initial.session_updates)
    assert initial.certificate is CertificateScope.FAMILY
    for version in ("one", "two", "three"):

        async def changed(event: sl.PressEvent, value: str = version) -> None:
            called.append(value)

        handler = HandlerSet((FrontendHandler("reuse", changed),), fallback=original)
        current_controls = replace(
            controls,
            items=(replace(sl.action("First", original, key="first"), on_trigger=handler), controls.items[1]),
        )
        current = plan(current_controls, target=V2, session=session)
        assert current.metrics.reuse == PlanReuse.ALLOCATION
        assert retained_allocation(current).identity == retained_allocation(initial).identity
        event = replace(testing.press_event(), metadata={"frontend": "reuse"})
        await current.bindings["first"].handler(event)
        await current.bindings["second"].handler(event)
        session.apply_updates(current.session_updates)
    assert called == ["one", "original", "two", "original", "three", "original"]
