"""Deterministic clocks and components for tests."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from squid_reactivity import state
from squid_ui.content.text import TextLike
from squid_ui.factories import paragraph
from squid_ui.runtime.definition import AnyComponent, Component


class ManualClock:
    """A monotonic and wall clock that only moves when a test moves it.

    One object for both readings so they cannot drift: `advance` moves them together, which is
    what makes a test about a deadline and a test about a timestamp agree about the same
    elapsed second. Callable, so it also stands in where a bare `now()` is expected.
    """

    def __init__(self, *, monotonic: float = 1_000.0, wall: datetime | None = None) -> None:
        self.value = monotonic
        self.wall = wall if wall is not None else datetime(2026, 1, 1, tzinfo=UTC)

    def __call__(self) -> float:
        return self.value

    def monotonic(self) -> float:
        return self.value

    def utc(self) -> datetime:
        return self.wall

    def advance(self, seconds: float) -> None:
        self.value += seconds
        self.wall += timedelta(seconds=seconds)


type Line = TextLike | Callable[[Any], TextLike]
"""One paragraph of a `text_component`: fixed text, or text read from the instance."""


def text_component(*lines: Line, **declared: object) -> AnyComponent:
    """Build a component rendering fixed text or instance-dependent callables as paragraphs.

    Keyword arguments declare initial reactive state; each callable receives the instance:

        subject = text_component(lambda self: f"count {self.count}", count=0)
    """

    def render(self: Any) -> list[Any]:
        return [paragraph(line(self) if callable(line) else line) for line in lines]

    namespace: dict[str, Any] = {name: state(value) for name, value in declared.items()}
    namespace["__annotations__"] = dict.fromkeys(declared, Any)
    namespace["render"] = render
    return type("TextComponent", (Component,), namespace)()
