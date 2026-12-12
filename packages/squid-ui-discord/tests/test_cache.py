"""Reuse planned layouts while binding controls to the current callbacks and presentation state.

Tests distinguish structural cache hits, exact snapshot reuse, and incremental replanning when text
grows within the available space. They also cover eviction and representative latency limits.
"""

from dataclasses import replace
from time import perf_counter

import pytest

import squid_ui as sl
from squid_i18n import Text as DeferredText
from squid_i18n import md, tr
from squid_ui import Palette, Role, Tone, fallback, form_trigger
from squid_ui.authoring.presentations import corresponds, losses, omit, ref
from squid_ui.authoring.semantic import (
    Action,
    Actions,
    Heading,
    List,
    ListItem,
    Navigation,
    NavOption,
    Paragraph,
    Section,
    Stack,
    Status,
)
from squid_ui.content.text import Localization, Markup
from squid_ui.ext.discord import DISCORD_V1_DPY27, DISCORD_V2_DPY27
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.planning.composition.v2 import V2CompositionRules
from squid_ui.ext.discord.primitives import Button, Lines, Panel, Row, Text, Variant, Variants
from squid_ui.ext.discord.rendering import render_message
from squid_ui.ext.html.target_types import HtmlAdapterCapability
from squid_ui.interactions.forms import FormSpec, TextField
from squid_ui.interactions.ownership import Controlled
from squid_ui.pages import PageEvent
from squid_ui.planning import CompositionOptions, ExactPlanCache, PartitionHintCache, plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.planning.interaction_handlers import SelectDestination
from squid_ui.planning.pagination.materialized import TurnPage
from squid_ui.planning.pagination.navigation import default_nav
from squid_ui.planning.result import PlanReuse
from squid_ui.runtime import PresentationState
from tests.support.planning import retained_allocation


async def _first(_event) -> None: ...


async def _second(_event) -> None: ...


async def _previous(_event) -> None: ...


async def _next(_event) -> None: ...


async def _submitted_first(_event) -> None: ...


async def _submitted_second(_event) -> None: ...


def test_palette_is_part_of_plan_cache_identity() -> None:
    cache = PartitionHintCache()
    document = Section(Heading("Brand"), (Paragraph("brand"),))

    first = plan(document, target=DISCORD_V2_DPY27, palette=Palette(brand=0x111111), cache=cache)
    second = plan(document, target=DISCORD_V2_DPY27, palette=Palette(brand=0x222222), cache=cache)

    assert not second.metrics.cache_hit
    first_panel = first.scene.expect_body(discord_scene.ComponentsV2).children[0]
    second_panel = second.scene.expect_body(discord_scene.ComponentsV2).children[0]
    assert isinstance(first_panel, discord_scene.Panel)
    assert isinstance(second_panel, discord_scene.Panel)
    assert (
        first_panel.accent,
        second_panel.accent,
    ) == (
        0x111111,
        0x222222,
    )


def test_plan_cache_separates_targets_with_different_capabilities() -> None:
    cache = PartitionHintCache()
    document = Variants(
        (
            Variant((Text("rich"),), requires=frozenset({HtmlAdapterCapability.RENDER_HTML})),
            Variant((Text("plain"),)),
        )
    )
    basic = sd.target_profile("test")
    rich = sd.target_profile("rich", capabilities=frozenset({HtmlAdapterCapability.RENDER_HTML}))

    first = plan(document, target=basic, cache=cache)
    second = plan(document, target=rich, cache=cache)

    assert not second.metrics.cache_hit
    assert first.scene.expect_body(discord_scene.ComponentsV2).children == (
        discord_scene.Text("plain", markup=Markup.DISCORD_MARKDOWN),
    )
    assert second.scene.expect_body(discord_scene.ComponentsV2).children == (
        discord_scene.Text("rich", markup=Markup.DISCORD_MARKDOWN),
    )


def test_cache_hit_reuses_structure_and_rebinds_current_handler() -> None:
    cache = PartitionHintCache()
    session = PresentationState()
    first = plan(
        Actions((Action("run", "Run", _first),), key="tools"),
        target=DISCORD_V2_DPY27,
        session=session,
        cache=cache,
    )
    second = plan(
        Actions((Action("run", "Run", _second),), key="tools"),
        target=DISCORD_V2_DPY27,
        session=session,
        cache=cache,
    )

    assert not first.metrics.cache_hit
    assert not second.metrics.partition_hint
    assert second.scene == first.scene
    assert second.bindings["run"].handler is _second


def test_partition_hint_recertifies_the_selected_controls(monkeypatch) -> None:
    cache = PartitionHintCache()

    def document(handler):
        return (
            *(Paragraph(f"component {index}") for index in range(35)),
            Actions(
                tuple(Action(f"run.{index}", f"Run {index}", handler) for index in range(5)),
                key="tools",
            ),
        )

    miss = plan(document(_first), target=DISCORD_V2_DPY27, cache=cache)
    hit = plan(document(_second), target=DISCORD_V2_DPY27, cache=cache)

    assert not hit.metrics.partition_hint
    assert hit.metrics.target_evaluations > 0
    assert hit.scene == miss.scene
    menu = next(
        node
        for node in hit.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Select)
    )
    assert all(route.handler is _second for route in hit.bindings[menu.action].routes.values())


def test_partition_hint_rebinds_the_current_form_handler(monkeypatch) -> None:
    cache = PartitionHintCache()
    spec = FormSpec("Edit", (TextField(key="name", label="Name"),))
    first = plan(
        form_trigger("Edit", spec, key="edit", on_submit=_submitted_first),
        target=DISCORD_V2_DPY27,
        cache=cache,
    )

    hit = plan(
        form_trigger("Edit", spec, key="edit", on_submit=_submitted_second),
        target=DISCORD_V2_DPY27,
        cache=cache,
    )

    assert hit.scene == first.scene
    assert hit.form_bindings["edit"].on_submit is _submitted_second


def test_structural_program_rebinds_managed_controls_to_the_current_session(monkeypatch) -> None:
    cache = PartitionHintCache()
    document = Navigation("pick", tuple(NavOption(key, key.upper()) for key in "abcdef"))
    first_session = PresentationState()
    current_session = PresentationState()
    plan(document, target=DISCORD_V2_DPY27, session=first_session, cache=cache)

    hit = plan(document, target=DISCORD_V2_DPY27, session=current_session, cache=cache)

    handler = hit.bindings["pick"].handler
    assert isinstance(handler, SelectDestination)
    assert handler.commit.session is current_session


def test_cache_hit_reuses_variant_positions_and_rebinds_the_selected_rung() -> None:
    cache = PartitionHintCache()

    def document(handler):
        button = Button("Run", handler, "run")
        return (
            *(Text(f"filler {index}") for index in range(35)),
            Variants(
                (
                    Variant(
                        (Panel((*tuple(Text(f"detail {index}") for index in range(5)), Row((button,)))),),
                        correspondence=tuple(
                            corresponds(ref("@content", "@0", f"@{index}"), "details") for index in range(5)
                        ),
                    ),
                    Variant((Row((button,)),), contract=losses(omit("details"))),
                ),
                content=Stack((Paragraph("Details", key="details"), button)),
            ),
        )

    miss = plan(document(_first), target=DISCORD_V2_DPY27, cache=cache)
    hit = plan(document(_second), target=DISCORD_V2_DPY27, cache=cache)

    assert not miss.metrics.partition_hint
    assert not hit.metrics.partition_hint
    assert hit.metrics.target_evaluations > 0
    assert hit.scene == miss.scene
    assert hit.bindings["run"].handler is _second


def test_cached_fallback_hint_recertifies_the_current_callback() -> None:
    """Shared hints reuse layout choices without retaining a previous render's callbacks."""
    cache = PartitionHintCache()

    def document(handler):
        return (
            *(Paragraph(f"component {index}") for index in range(35)),
            fallback(
                Stack(tuple(Paragraph(f"primary {index}") for index in range(10))),
                Actions((Action("run", "Run", handler),), key="fallback-actions"),
            ),
        )

    miss = plan(document(_first), target=DISCORD_V2_DPY27, cache=cache)
    hit = plan(document(_second), target=DISCORD_V2_DPY27, cache=cache)

    assert not hit.metrics.partition_hint
    assert hit.metrics.target_evaluations > 0
    assert hit.scene == miss.scene
    assert hit.bindings["run"].handler is _second


def _never_measured(*_args, **_kwargs):
    message = "a cache hit must not measure"
    raise AssertionError(message)


def test_plan_cache_evicts_the_least_recently_used_entry() -> None:
    cache = PartitionHintCache(capacity=2)
    cache.remember_partitions("first", {})
    cache.remember_partitions("second", {})
    assert cache.partition_hint("first") == {}
    cache.remember_partitions("third", {})
    assert cache.partition_hint("second") is None
    assert len(cache) == 2


def test_shared_pagination_sends_controlled_page_turns_to_the_current_render() -> None:
    cache = PartitionHintCache()

    async def first(event: PageEvent) -> None: ...

    async def second(event: PageEvent) -> None: ...

    def document(on_change):
        return Lines(("first", "second", "third")).paged(key="traceback", page_size=1, page=1, on_change=on_change)

    plan(document(first), target=DISCORD_V2_DPY27, nav=default_nav, cache=cache)
    cached = plan(document(second), target=DISCORD_V2_DPY27, nav=default_nav, cache=cache)

    assert cached.certificate is CertificateScope.FAMILY
    handler = cached.bindings["__cursor_next.traceback"].handler
    assert isinstance(handler, TurnPage)
    assert handler.commit.owner == Controlled(1, second)


def test_shared_pagination_binds_custom_pager_controls() -> None:
    cache = PartitionHintCache()

    def nav(context):
        return (
            Row(
                (
                    Button("Previous", _previous, f"prev.{context.key}"),
                    Button("Next", _next, f"next.{context.key}"),
                )
            ),
        )

    document = Lines(("first", "second", "third")).paged(key="traceback", page_size=1)
    plan(document, target=DISCORD_V2_DPY27, nav=nav, cache=cache)
    cached = plan(document, target=DISCORD_V2_DPY27, nav=nav, cache=cache)

    assert cached.certificate is CertificateScope.FAMILY
    assert cached.bindings["prev.traceback"].handler is _previous
    assert cached.bindings["next.traceback"].handler is _next


def test_shared_pagination_stages_equivalent_cursors_with_or_without_a_cache() -> None:
    document = Lines(("first", "second", "third")).paged(key="traceback", page_size=1)
    miss = plan(document, target=DISCORD_V2_DPY27, session=PresentationState())

    cache = PartitionHintCache()
    plan(document, target=DISCORD_V2_DPY27, session=PresentationState(), cache=cache)
    hit = plan(document, target=DISCORD_V2_DPY27, session=PresentationState(), cache=cache)

    assert hit.certificate is CertificateScope.FAMILY
    hit_state, miss_state = PresentationState(), PresentationState()
    hit_state.apply_updates(hit.session_updates)
    miss_state.apply_updates(miss.session_updates)
    assert hit_state.cursors
    assert hit_state.cursors == miss_state.cursors
    assert hit.scene == miss.scene


@pytest.mark.parametrize("automatic", [False, True])
def test_exact_memo_skips_cache_key_lowering_and_binding_collection(monkeypatch, automatic: bool) -> None:
    document = Actions((Action("run", "Run", _first),), key="tools")
    session = PresentationState()
    snapshot = ExactPlanCache()
    options = CompositionOptions(automatic=automatic)
    first = plan(document, target=DISCORD_V2_DPY27, session=session, snapshot=snapshot, composition=options)

    monkeypatch.setattr("squid_ui.planning.planner._Planner.plan", _never_measured)
    monkeypatch.setattr("squid_ui.planning.planner.prepare_bindings", _never_measured)
    exact = plan(document, target=DISCORD_V2_DPY27, session=session, snapshot=snapshot, composition=options)

    assert exact.scene is first.scene
    assert exact.bindings is first.bindings
    assert exact.metrics.reuse is PlanReuse.EXACT


def test_text_growth_is_recertified_against_the_current_capacity(monkeypatch) -> None:
    cases = []
    for make_document in (Text, Paragraph):
        expected = plan(make_document("x" * 2500), target=DISCORD_V2_DPY27)
        cache = PartitionHintCache()
        plan(make_document("x" * 2000), target=DISCORD_V2_DPY27, cache=cache)
        cases.append((make_document, expected, cache))

    for make_document, expected, cache in cases:
        incremental = plan(make_document("x" * 2500), target=DISCORD_V2_DPY27, cache=cache)

        assert incremental.scene == expected.scene
        assert incremental.report.events == expected.report.events
        assert incremental.metrics.target_evaluations > 0


def test_classic_text_growth_is_recertified_against_the_current_capacity(monkeypatch) -> None:
    expected = plan(Text("x" * 2500).truncate(), target=DISCORD_V1_DPY27)
    cache = PartitionHintCache()
    plan(Text("x" * 2000).truncate(), target=DISCORD_V1_DPY27, cache=cache)

    incremental = plan(Text("x" * 2500).truncate(), target=DISCORD_V1_DPY27, cache=cache)

    assert incremental.scene == expected.scene
    assert incremental.report.events == expected.report.events
    assert incremental.metrics.target_evaluations > 0


def test_text_growth_searches_when_it_crosses_headroom(monkeypatch) -> None:
    cache = PartitionHintCache()
    plan(Text("x" * 2000).truncate(), target=DISCORD_V2_DPY27, cache=cache)
    result = plan(Text("x" * 4500).truncate(), target=DISCORD_V2_DPY27, cache=cache)

    assert result.metrics.target_evaluations > 0
    assert result.metrics.reuse is PlanReuse.MISS
    assert not result.metrics.cache_hit


def test_plan_cache_separates_locales() -> None:
    cache = PartitionHintCache()
    document = Paragraph(tr(t"test-hello = Hello"))
    english = Localization("en")
    translated = Localization("fr", ("test-hello = Bonjour",))

    first = plan(document, target=DISCORD_V2_DPY27, localization=english, cache=cache)
    second = plan(document, target=DISCORD_V2_DPY27, localization=translated, cache=cache)

    assert not second.metrics.cache_hit
    assert first.scene != second.scene


@pytest.mark.parametrize(
    ("first_text", "second_text"),
    [
        (DeferredText("first"), DeferredText("second")),
        (DeferredText("**literal**"), md("**literal**")),
        (tr("Hello", key="hello"), tr("Hello", key="other")),
        (md(t"**{DeferredText('first')}**"), md(t"**{DeferredText('second')}**")),
    ],
)
def test_plan_cache_distinguishes_unresolved_text(first_text: DeferredText, second_text: DeferredText) -> None:
    cache = PartitionHintCache()
    plan(Paragraph(first_text), target=DISCORD_V2_DPY27, cache=cache)
    changed = plan(Paragraph(second_text), target=DISCORD_V2_DPY27, cache=cache)
    fresh = plan(Paragraph(second_text), target=DISCORD_V2_DPY27)

    assert changed.metrics.target_evaluations > 0
    assert changed.scene == fresh.scene


def test_plan_cache_reuses_equal_translations_and_invalidates_changed_bindings() -> None:
    def document(name: str) -> sl.semantic.Paginated:
        greeting = tr(t"Hello {name}", key="greeting")
        return sl.paginated(Paragraph(DeferredText(t"Notice: {greeting}")), key="notices")

    cache = PartitionHintCache()
    localization = Localization("fr", ("greeting = Bonjour { $name }",))
    first = plan(document("Ann"), target=DISCORD_V2_DPY27, localization=localization, cache=cache)
    same = plan(document("Ann"), target=DISCORD_V2_DPY27, localization=localization, cache=cache)
    changed = plan(document("Bob"), target=DISCORD_V2_DPY27, localization=localization, cache=cache)
    fresh = plan(document("Bob"), target=DISCORD_V2_DPY27, localization=localization)

    assert same.metrics.partition_hint
    assert same.scene == first.scene
    assert changed.metrics.target_evaluations > 0
    assert changed.scene == fresh.scene
    assert changed.scene != first.scene


def test_realistic_queue_plan_and_draw_meets_latency_budget() -> None:
    document = List(
        tuple(ListItem(str(index), f"Build {index}: compact queue status and author") for index in range(36)),
        key="build-queue",
    )

    cold = []
    for _ in range(15):
        started = perf_counter()
        render_message(document, cache=PartitionHintCache())
        cold.append(perf_counter() - started)

    cache = PartitionHintCache()
    session = PresentationState()
    first = render_message(document, cache=cache, session=session)
    session.apply_updates(first.plan.session_updates)
    warm = []
    for _ in range(50):
        started = perf_counter()
        result = render_message(document, cache=cache, session=session)
        warm.append(perf_counter() - started)
        assert retained_allocation(result.plan) is retained_allocation(first.plan)

    assert _p95(cold) < 0.100
    assert _p95(warm) < 0.010


def _p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    return ordered[int((len(ordered) - 1) * 0.95)]


def test_custom_role_overrides_and_markers_invalidate_cached_plans() -> None:
    cache = PartitionHintCache()
    role = Role("build.pending", Tone.WARNING, marker="⏳ ")
    document = Section(Heading("Build"), (Paragraph("pending"),), accent=role)
    first = plan(document, target=DISCORD_V2_DPY27, palette=Palette(roles={role.name: 0x111111}), cache=cache)
    second = plan(document, target=DISCORD_V2_DPY27, palette=Palette(roles={role.name: 0x222222}), cache=cache)
    assert not second.metrics.cache_hit
    assert first.scene != second.scene

    before = plan(Status("Pending", tone=role), target=DISCORD_V2_DPY27, cache=cache)
    after = plan(Status("Pending", tone=replace(role, marker="")), target=DISCORD_V2_DPY27, cache=cache)
    assert not after.metrics.cache_hit
    assert before.scene != after.scene


def test_keyed_action_sections_reorder_rebind_and_recover_from_overflow() -> None:
    cache = ExactPlanCache()
    session = PresentationState()

    def row(key, text, handler):
        return sl.cluster(
            sl.paragraph(text), sl.action_row(sl.action("Edit", handler, key=f"edit_{key}")), key=key
        ).unbreakable()

    def render(*rows):
        return plan(rows, target=DISCORD_V2_DPY27, session=session, snapshot=cache)

    first = render(row("a", "One", _first), row("b", "Two", _first))
    cache.commit(first, session)
    a, b = first.scene.expect_body(discord_scene.ComponentsV2).children
    with pytest.raises(CompositionInfeasibleError):
        render(row("b", "x" * 6500, _second), row("a", "One", _second))
    current = render(row("b", "Changed", _second), row("a", "One", _second))
    new_b, new_a = current.scene.expect_body(discord_scene.ComponentsV2).children
    assert new_a is a
    assert new_b != b
    assert current.bindings["edit_a"].handler is _second
    assert current.bindings["edit_b"].handler is _second
    assert cache.committed is first


@pytest.mark.parametrize("in_panel", [False, True])
def test_prepared_section_matches_ordinary_planning_across_locales(in_panel, monkeypatch) -> None:
    cache = ExactPlanCache()
    name = "Alex"
    greeting = tr(t"Hello {name}", key="greeting")
    row = sl.cluster(sl.paragraph(greeting), sl.action_row(sl.action("Edit", _first, key="edit")), key="profile")
    document = sl.section(row) if in_panel else row
    translations = [
        Localization(language, (f"greeting = {word} {{ $name }}",))
        for language, word in (("fr", "Bonjour"), ("de", "Hallo"))
    ]
    for localization in translations:
        actual = plan(document, target=DISCORD_V2_DPY27, localization=localization, snapshot=cache)
        with monkeypatch.context() as patch:
            patch.setattr(V2CompositionRules, "offers", V2CompositionRules._ordinary_offers)
            expected = plan(document, target=DISCORD_V2_DPY27, localization=localization)
        assert actual.scene == expected.scene
        assert actual.bindings == expected.bindings
        assert actual.cost == expected.cost
        assert actual.report.selected_offers == expected.report.selected_offers
        assert actual.report.regions == expected.report.regions


def test_equivalent_sections_skip_discovery_and_bind_the_current_action(monkeypatch) -> None:
    cache = ExactPlanCache()

    def document(notice, handler, *, available=True):
        return (
            sl.paragraph(notice),
            sl.cluster(
                sl.paragraph(md(t"**Profile**")),
                sl.action_row(sl.action(tr(t"Edit", key="edit"), handler, key="edit", available=available)),
                key="profile",
            ),
        )

    first = plan(document("Before", _first), target=DISCORD_V2_DPY27, snapshot=cache)
    with monkeypatch.context() as patch:

        def unexpected(*args):
            pytest.fail("unchanged section rediscovered its paragraph")

        patch.setattr("squid_ui.ext.discord.planning.composition.v2.sections.paragraph_offers", unexpected)
        second = plan(document("After", _second), target=DISCORD_V2_DPY27, snapshot=cache)
    assert (
        first.scene.expect_body(discord_scene.ComponentsV2).children[-1]
        is second.scene.expect_body(discord_scene.ComponentsV2).children[-1]
    )
    assert second.bindings["edit"].handler is _second

    disabled = document("After", _second, available=False)
    assert (
        plan(disabled, target=DISCORD_V2_DPY27, snapshot=cache).scene == plan(disabled, target=DISCORD_V2_DPY27).scene
    )


def test_section_with_live_translation_binding_matches_fresh_plan() -> None:
    class Name:
        current = "First"

        def as_text(self):
            return DeferredText(self.current)

    name = Name()
    greeting = tr(t"Hello {name}", key="greeting")
    row = sl.cluster(sl.paragraph(greeting), sl.action_row(sl.action("Edit", _first, key="edit")), key="profile")
    cache = ExactPlanCache()
    original = plan((sl.paragraph("Before"), row), target=DISCORD_V2_DPY27, snapshot=cache)
    name.current = "Second"
    doc = (sl.paragraph("After"), row)
    updated = plan(doc, target=DISCORD_V2_DPY27, snapshot=cache)
    assert (
        original.scene.expect_body(discord_scene.ComponentsV2).children[-1]
        != updated.scene.expect_body(discord_scene.ComponentsV2).children[-1]
    )
    assert updated.scene == plan(doc, target=DISCORD_V2_DPY27).scene


def test_reused_section_rechecks_control_ownership_and_text_constraints() -> None:
    cache = ExactPlanCache()
    paragraph = sl.paragraph("A paragraph with enough text to allow shortening.")
    row = sl.cluster(paragraph, sl.action_row(sl.action("Open", _first, key="open")), key="profile")
    initial = plan(row, target=DISCORD_V2_DPY27, snapshot=cache)
    assert "open" in initial.bindings
    other = sl.actions(sl.action("Open another", _second, key="open"), key="other", overflow="menu")
    for doc in ((row, other), (row.truncate(),), (row.budget(prefer=60, stretch=60),)):
        warm = plan(doc, target=DISCORD_V2_DPY27, snapshot=cache)
        cold = plan(doc, target=DISCORD_V2_DPY27)
        assert warm.scene == cold.scene
        assert warm.bindings == cold.bindings
        assert warm.report.selected_offers == cold.report.selected_offers


def test_forced_assignment_recertifies_and_recovers_from_overflow() -> None:
    cache = ExactPlanCache()
    session = PresentationState()

    def document(notice, handler):
        return (
            sl.paragraph(notice),
            sl.cluster(sl.paragraph("Profile"), sl.action_row(sl.action("Edit", handler, key="edit")), key="profile"),
        )

    initial = plan(document("Before", _first), target=DISCORD_V2_DPY27, snapshot=cache, session=session)
    session.apply_updates(initial.session_updates)
    cache.commit(initial, session)
    oversized = document("x" * 6500, _second)
    with pytest.raises(CompositionInfeasibleError):
        plan(oversized, target=DISCORD_V2_DPY27, snapshot=cache, session=session)
    assert cache.committed is initial

    changed = document("After", _second)
    warm = plan(changed, target=DISCORD_V2_DPY27, snapshot=cache, session=session)
    cold = plan(changed, target=DISCORD_V2_DPY27)
    assert warm.scene == cold.scene
    assert warm.report.selected_offers == cold.report.selected_offers
    assert warm.cost == cold.cost
    assert warm.metrics.generated_states == cold.metrics.generated_states
    assert warm.metrics.target_evaluations == cold.metrics.target_evaluations == 1
    assert warm.bindings["edit"].handler is _second

    alternatives = (fallback(sl.paragraph("x" * 6500), sl.paragraph("Fallback")), changed[1])
    warm = plan(alternatives, target=DISCORD_V2_DPY27, snapshot=cache, session=session)
    cold = plan(alternatives, target=DISCORD_V2_DPY27)
    assert warm.scene == cold.scene
    assert warm.report.selected_offers == cold.report.selected_offers


def test_forced_siblings_do_not_multiply_search_states() -> None:
    def with_siblings(count: int):
        before = tuple(sl.paragraph(f"before {i}") for i in range(count))
        after = tuple(sl.paragraph(f"after {i}") for i in range(count))
        choice = fallback(sl.paragraph("Preferred"), sl.paragraph("Alternative"))
        return plan((*before, choice, *after), target=DISCORD_V2_DPY27)

    small = with_siblings(1)
    large = with_siblings(12)
    assert large.metrics.generated_states == small.metrics.generated_states
    assert large.metrics.target_evaluations == small.metrics.target_evaluations
    children = large.scene.expect_body(discord_scene.ComponentsV2).children
    assert [node.content for node in children if isinstance(node, discord_scene.Text)] == [
        *(f"before {i}" for i in range(12)),
        "Preferred",
        *(f"after {i}" for i in range(12)),
    ]
