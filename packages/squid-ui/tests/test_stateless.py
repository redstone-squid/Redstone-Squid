"""Inline layout shares its parent's lifetime and subscriptions."""

from dataclasses import dataclass
from typing import override

import squid_ui as sl
from squid_ui.runtime import ComponentRuntime


def test_inline_layout_shares_context_and_subscriptions() -> None:
    prefix = sl.ContextKey[str]("prefix")

    @dataclass(frozen=True, slots=True)
    class Label(sl.StatelessComponent):
        name: str

        @override
        def render(self) -> sl.LayoutNode:
            text = f"{self.inject(prefix)} {self.name} {screen.count}"
            return sl.paragraph(text)

    class Row(sl.StatelessComponent):
        @override
        def render(self) -> sl.LayoutNode:
            return sl.stack(Label("Alex"))

    class Screen(sl.Component):
        count = sl.state(1)
        greeting = sl.state("Hi")

        @override
        def render(self) -> sl.LayoutNode:
            self.provide(prefix, self.greeting)
            return Row()

    screen = Screen()
    runtime = ComponentRuntime(screen)

    def display(expected: str) -> None:
        candidate = runtime.prepare(reuse_committed=True)
        assert candidate.tree.components == {"$": screen}
        assert candidate.tree.nodes == (sl.stack(sl.paragraph(expected)),)
        runtime.commit(candidate)

    display("Hi Alex 1")
    screen.count += 1
    display("Hi Alex 2")
    screen.greeting = "Hello"
    display("Hello Alex 2")
