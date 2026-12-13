"""Inline layout shares its parent's lifetime and subscriptions."""

from dataclasses import dataclass
from typing import override

import pytest

import squid_ui as sl
from squid_ui.runtime import ComponentRuntime


def test_inline_memo_tracks_inputs_context_and_reads_across_hits() -> None:
    prefix = sl.ContextKey[str]("prefix")
    renders: list[str] = []

    @dataclass(slots=True)
    class Label(sl.StatelessComponent, memo=True):
        name: str

        @override
        def render(self) -> sl.LayoutNode:
            text = f"{self.inject(prefix)} {self.name} {screen.count}"
            renders.append(text)
            return sl.paragraph(text)

    class Row(sl.StatelessComponent):
        @override
        def render(self) -> sl.LayoutNode:
            return sl.stack(Label(screen.name), sl.paragraph(str(screen.other)))

    class Screen(sl.Component):
        count = sl.state(1)
        other = sl.state(0)
        name = sl.state("Alex")
        greeting = sl.state("Hi")

        @override
        def render(self) -> sl.LayoutNode:
            self.provide(prefix, self.greeting)
            return Row()

    screen = Screen()
    runtime = ComponentRuntime(screen)

    def display() -> None:
        candidate = runtime.prepare()
        assert candidate.tree.components == {"$": screen}
        assert candidate.tree.nodes == (sl.stack(sl.paragraph(renders[-1]), sl.paragraph(str(screen.other))),)
        runtime.commit(candidate)

    display()
    screen.other += 1
    display()
    screen.count += 1
    display()
    screen.name = "Sam"
    display()
    screen.greeting = "Hello"
    display()
    assert renders == ["Hi Alex 1", "Hi Alex 2", "Hi Sam 2", "Hello Sam 2"]


def test_memo_requires_value_equality() -> None:
    class Label(sl.StatelessComponent, memo=True):
        @override
        def render(self) -> sl.LayoutNode:
            return sl.paragraph("label")

    class Screen(sl.Component):
        @override
        def render(self) -> sl.LayoutNode:
            return Label()

    with pytest.raises(sl.errors.LayoutError, match="__eq__"):
        ComponentRuntime(Screen()).prepare()
