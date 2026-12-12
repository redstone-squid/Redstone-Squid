"""Contextual content participates in fitting and stays private until delivery."""

from typing import override

import pytest

import squid_ui as sl
import squid_ui.ext.html as html
from squid_reactivity import ReactiveWriteError
from squid_ui.authoring.semantic import Heading
from squid_ui.planning import plan
from squid_ui.selectors import select


def test_footer_resolves_materialized_count_and_generated_queries() -> None:
    results = sl.region_ref("results")
    calls: list[int] = []

    def footer(ctx: sl.LayoutContext) -> sl.LayoutNode:
        total = ctx.region(results).page_count.require()
        calls.append(total)
        assert ctx.authored.query(select(Heading)).count() == 0
        return sl.heading(f"{total} pages")

    document = sl.stack(
        sl.bullets(*(sl.bullet(str(i), key=f"item-{i}") for i in range(23)), key="results", group_size=10),
        sl.context(footer, key="footer"),
    )
    result = plan(document, target=html.target())
    assert "3 pages" in sl.scene.Codec.dumps(result.scene)
    assert result.metrics.context_rounds >= 2
    assert result.certificate is sl.planning.CertificateScope.FAMILY
    assert result.layout is not None
    assert result.layout.placed.query(select(Heading)).count() == 1
    assert result.layout.authored.query(select(Heading)).count() == 0
    assert calls == [3, 3]


def test_context_callbacks_cannot_write_or_sample_live_reactive_state() -> None:
    class Counter(sl.Component):
        value = sl.state(0)

        @override
        def render(self) -> sl.LayoutNode:
            return sl.paragraph(str(self.value))

    counter = Counter()

    def write(_ctx: sl.LayoutContext) -> sl.LayoutNode:
        counter.value += 1
        return sl.paragraph("changed")

    with pytest.raises(ReactiveWriteError):
        plan(sl.context(write, key="write"), target=html.target())
    assert counter.value == 0
    with pytest.raises(sl.errors.LayoutError, match="capture reactive inputs"):
        plan(sl.context(lambda _ctx: sl.paragraph(str(counter.value)), key="read"), target=html.target())
    with pytest.raises(sl.errors.LayoutError, match="constructed during rendering"):
        plan(sl.context(lambda _ctx: Counter(), key="construct"), target=html.target())


def test_nonconverging_branch_uses_a_declared_fallback() -> None:
    def oscillate(ctx: sl.LayoutContext) -> sl.LayoutNode:
        return sl.heading("present") if ctx.placed.query(select(Heading)).count() == 0 else sl.stack()

    result = plan(sl.fallback(sl.context(oscillate, key="switch"), sl.paragraph("safe")), target=html.target())
    assert "safe" in sl.scene.Codec.dumps(result.scene)
    assert any(event.code == "context.rejected" for event in result.report.events)
