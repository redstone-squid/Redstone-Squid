"""Structural hints never retain handlers or stand in for current certification."""

import squid_ui as ui
from squid_ui import testing
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.caches import ExactPlanCache
from squid_ui.planning.result import PlanReuse
from squid_ui.planning.target import AdapterProfile
from squid_ui.presentation_state import PresentationState
from tests.support.planning import retained_allocation

V2 = components_v2_target(AdapterProfile(DiscordAdapter, "reuse", ">=1"))
REGION = OccurrenceId(("root", "r"))
OPTIONS = CompositionOptions(automatic=True, partitions={REGION: (2, 4)})


async def test_callback_only_render_reuses_certificate_and_refreshes_every_page() -> None:
    called: list[str] = []

    def document(version: str) -> ui.Document:
        async def handler(event: ui.PressEvent) -> None:
            called.append(version)

        return ui.Document(
            (
                ui.paginated(
                    *(
                        ui.actions(ui.action(key, handler, key=key), key=f"row-{key}", overflow="menu")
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


async def test_rebound_controls_match_a_cold_plan_on_every_page() -> None:
    calls: list[str] = []

    def make(version: str) -> ui.semantic.Paginated:
        async def changed(event: object) -> None:
            calls.append(version)

        return ui.paginated(
            ui.choices(ui.choice("A", key="a"), key="menu", on_change=changed),
            ui.toggle("Toggle", key="toggle", on_change=changed),
            ui.choices(ui.choice_row(ui.choice("B", key="b"), ui.choice("C", key="c")), key="board", on_change=changed),
            ui.form_trigger(
                "Edit", ui.forms.FormSpec("Edit", (ui.forms.TextField("Name", "name"),)), key="edit", on_submit=changed
            ),
            key="r",
            title="R",
        )

    session = PresentationState()
    first = plan(make("old"), target=V2, session=session, composition=OPTIONS)
    session.apply_updates(first.session_updates)
    document = make("new")
    current = plan(document, target=V2, session=session, composition=OPTIONS)
    cold = plan(document, target=V2, composition=OPTIONS, session=session, snapshot=ExactPlanCache(reuse=False))
    assert current.metrics.reuse == PlanReuse.ALLOCATION
    assert current.metrics.target_evaluations == 0
    for page in (0, 1):
        reused = current.for_page({REGION: page})
        fresh = cold.for_page({REGION: page})
        assert reused.scene == fresh.scene
        assert reused.bindings == fresh.bindings
        assert reused.form_bindings == fresh.form_bindings
    await current.bindings["menu"].handler(testing.selection_event("a"))
    await current.bindings["toggle"].handler(testing.press_event())
    second = current.for_page({REGION: 1})
    await second.bindings["board.b"].handler(testing.press_event())
    await second.form_bindings["edit"].on_submit(testing.submit_event())
    await first.bindings["toggle"].handler(testing.press_event())
    assert calls == ["new"] * 4 + ["old"]


async def test_windowed_single_pick_replaces_a_selection_on_another_page() -> None:
    changes: list[ui.ChoiceEvent] = []

    async def handler(event: ui.ChoiceEvent) -> None:
        changes.append(event)

    result = plan(
        ui.choices(
            *(ui.choice(str(index), key=str(index)) for index in range(26)),
            key="pick",
            selection=("0",),
            on_change=handler,
        ).windowed(initial="25"),
        target=V2,
    )
    await result.bindings["pick"].handler(testing.selection_event())
    await result.bindings["pick"].handler(testing.selection_event("25"))
    assert [(change.selected, change.removed) for change in changes] == [(("25",), ("0",))]


def test_delivered_forms_win_only_ties() -> None:
    def section(key: str, size: int) -> ui.LayoutNode:
        full = ui.stack(ui.paragraph("x" * size, key="text"), key="body")
        return ui.presentations.alternatives(
            ui.presentations.alternative(full, key="full", fidelity=ui.presentations.equivalent()),
            ui.presentations.alternative(
                ui.paragraph("brief", key="brief"),
                key="brief",
                fidelity=ui.presentations.equivalent(),
                preference=1,
                correspondence=(ui.presentations.corresponds("brief", "body"),),
            ),
            content=full,
            key=key,
        )

    def forms(size: int, session: PresentationState, *, delivered: bool = True) -> dict[str, str]:
        document = ui.stack(ui.paragraph("d" * size, key="intro"), section("a", 800), section("b", 1600), key="screen")
        result = ui.planning.plan(document, target=V2, session=session)
        if delivered:
            session.apply_updates(result.session_updates)
        return {
            str(identity.path[-1]): key
            for identity, key in result.report.selected_offers
            if identity.path[-1] in ("a", "b")
        }

    session = PresentationState()
    only_b = {"a": "full", "b": "brief"}
    assert forms(1900, PresentationState()) == {"a": "brief", "b": "full"}
    assert forms(2600, session, delivered=False) == only_b
    assert not session.forms
    assert forms(2600, session) == only_b
    # Shortening either section now fits, so the reader keeps the one already shortened.
    assert forms(1900, session) == only_b
    assert forms(1000, session) == {"a": "full", "b": "full"}
