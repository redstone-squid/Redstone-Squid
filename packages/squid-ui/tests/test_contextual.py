"""Contextual content participates in fitting and stays private until delivery."""

from typing import override

import pytest

import squid_ui as ui
import squid_ui.ext.html as html
from squid_reactivity import ReactiveWriteError
from squid_ui.authoring.semantic import Heading
from squid_ui.ext.discord import testing as discord_testing
from squid_ui.planning import plan
from squid_ui.selectors import select


def test_footer_resolves_materialized_count_and_generated_queries() -> None:
    calls: list[int] = []
    results = ui.ref()

    def footer(ctx: ui.LayoutContext) -> ui.LayoutNode:
        total = ctx.plan[results].region.page_count.require()
        calls.append(total)
        assert ctx.authored.query(select(Heading)).count() == 0
        return ui.heading(f"{total} pages")

    document = ui.stack(
        ui.bullets(*(ui.bullet(str(i), key=f"item-{i}") for i in range(23)), key="results", group_size=10, ref=results),
        ui.context(footer, key="footer"),
    )
    result = plan(document, target=html.target())
    assert "3 pages" in ui.scene.Codec.dumps(result.scene)
    assert result.metrics.context_rounds >= 2
    assert result.certificate is ui.planning.CertificateScope.FAMILY
    assert result.layout is not None
    assert result.layout.placed.query(select(Heading)).count() == 1
    assert result.layout.authored.query(select(Heading)).count() == 0
    assert calls == [3, 3]


def test_context_callbacks_cannot_write_or_sample_live_reactive_state() -> None:
    class Counter(ui.Component):
        value = ui.state(0)

        @override
        def render(self) -> ui.LayoutNode:
            return ui.paragraph(str(self.value))

    counter = Counter()

    def write(_ctx: ui.LayoutContext) -> ui.LayoutNode:
        counter.value += 1
        return ui.paragraph("changed")

    with pytest.raises(ReactiveWriteError):
        plan(ui.context(write, key="write"), target=html.target())
    assert counter.value == 0
    with pytest.raises(ui.errors.LayoutError, match="capture reactive inputs"):
        plan(ui.context(lambda _ctx: ui.paragraph(str(counter.value)), key="read"), target=html.target())
    with pytest.raises(ui.errors.LayoutError, match="constructed during rendering"):
        plan(ui.context(lambda _ctx: Counter(), key="construct"), target=html.target())


def test_nonconverging_branch_uses_a_declared_fallback() -> None:
    def oscillate(ctx: ui.LayoutContext) -> ui.LayoutNode:
        return ui.heading("present") if ctx.placed.query(select(Heading)).count() == 0 else ui.stack()

    result = plan(ui.fallback(ui.context(oscillate, key="switch"), ui.paragraph("safe")), target=html.target())
    assert "safe" in ui.scene.Codec.dumps(result.scene)
    assert any(event.code == "context.rejected" for event in result.report.events)


@pytest.mark.parametrize("crowded", [False, True])
def test_content_elsewhere_can_read_what_the_planner_decided(crowded: bool) -> None:
    body, part = ui.ref(), ui.ref()

    def summary(ctx: ui.LayoutContext) -> ui.LayoutNode:
        assert not ctx.plan[part["row"]].shortened
        cut, stepped, dropped = ctx.plan[part["cut"]], ctx.plan[part["stepped"]], ctx.plan[part["dropped"]]
        return ui.note(f"{cut.shortened} {stepped.form} {dropped.shown} {ctx.plan[body].shortened}")

    long = "x" * (1600 if crowded else 100)
    result = plan(
        ui.stack(
            ui.context(summary, key="summary"),
            ui.stack(
                ui.paragraph("row", ref=part["row"]),
                ui.paragraph(long, ref=part["cut"]).truncate(),
                ui.fallback(ui.paragraph(long), ui.paragraph("short"), ref=part["stepped"]),
                ui.paragraph(long, ref=part["dropped"]).optional(),
                ui.paragraph("y" * 3000 if crowded else "y").intact(),
                ref=body,
            ),
        ),
        target=discord_testing.target_profile("planner-decisions"),
    )
    expected = "True 1 False True" if crowded else "False 0 True False"
    assert expected in ui.scene.Codec.dumps(result.scene)
