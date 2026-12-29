"""Inline layout shares its parent's lifetime and subscriptions."""

from dataclasses import dataclass
from typing import override

import squid_ui as ui
from squid_ui.paths import ROOT
from squid_ui.runtime import ComponentRuntime


def test_inline_layout_shares_context_and_subscriptions() -> None:
    prefix = ui.ContextKey[str]("prefix")

    @dataclass(frozen=True, slots=True)
    class Label(ui.StatelessComponent):
        name: str

        @override
        def render(self) -> ui.LayoutNode:
            text = f"{ui.use(prefix)} {self.name} {screen.count}"
            return ui.paragraph(text)

    class Row(ui.StatelessComponent):
        @override
        def render(self) -> ui.LayoutNode:
            return ui.stack(Label("Alex"))

    class Screen(ui.Component):
        count: int = ui.state(1)
        greeting: str = ui.state("Hi")

        @override
        def render(self) -> ui.LayoutNode:
            ui.provide(prefix, self.greeting)
            return Row()

    screen = Screen()
    runtime = ComponentRuntime(screen)

    def display(expected: str) -> None:
        candidate = runtime.prepare(reuse_committed=True)
        assert candidate.tree.components == {ROOT: screen}
        assert candidate.tree.nodes == (ui.stack(ui.paragraph(expected)),)
        runtime.commit(candidate)

    display("Hi Alex 1")
    screen.count += 1
    display("Hi Alex 2")
    screen.greeting = "Hello"
    display("Hello Alex 2")
