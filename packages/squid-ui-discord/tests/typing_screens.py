"""Pyrefly fixture for Screen construction and scoped presentation."""

from typing import Any, assert_type, override

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid_ui.ext.discord import (
    Cancelled,
    Completed,
    PressEvent,
    Request,
    ResponseSpec,
    Scope,
    Screen,
    ScreenCancelReason,
    ScreenResultEvent,
    SessionSpec,
)


class RequiredArguments(Screen):
    def __init__(self, label: str, *, count: int) -> None:
        self.label = label
        self.count = count

    @override
    def render(self):
        return ui.heading(f"{self.label}: {self.count}")


async def construction_and_presentation(scope: Scope[object], source: Any) -> None:
    request = await scope.request(source)
    await request.respond(RequiredArguments("ready", count=2))
    await request.respond(RequiredArguments(2, count="wrong"))  # pyright: ignore[reportArgumentType]  # pyrefly: ignore[bad-argument-type]
    await request.respond(RequiredArguments("missing"))  # pyright: ignore[reportCallIssue]  # pyrefly: ignore[missing-argument]
    await request.respond(RequiredArguments("ready", count=2), None)  # pyright: ignore[reportCallIssue]  # pyrefly: ignore[no-matching-overload]


class PresetOwner:
    pass


class TypedScreen(Screen[None, PresetOwner]):
    policy = ResponseSpec(session=SessionSpec("typed-screen"))

    @override
    def render(self):
        assert_type(self.owner, PresetOwner)
        assert_type(self.opening, Request[PresetOwner] | None)
        assert_type(self.session, sd.sessions.Session | None)
        if self.opening is not None:
            assert_type(self.opening.owner, PresetOwner)
        return ui.heading("Typed")


class StringResult(Screen[str]):
    @override
    def render(self) -> ui.LayoutNode:
        return ui.heading("Choose")

    async def choose(self, event: PressEvent) -> None:
        self.complete(event, "chosen")
        self.complete(event, 1)  # pyright: ignore[reportArgumentType]  # pyrefly: ignore[bad-argument-type]


class ResultParent(Screen):
    @override
    def render(self) -> ui.LayoutNode:
        return ui.heading("Parent")

    async def open(self, event: PressEvent) -> None:
        async def accepted(result: ScreenResultEvent[str]) -> None:
            assert_type(result.value, str)
            assert_type(result.context, Request[Any])

        await self.open_child(event, StringResult(), on_result=accepted)


async def wait_for_typed_result(screen: StringResult) -> None:
    result = await screen.wait()
    assert_type(result, Completed[str] | Cancelled)
    if isinstance(result, Completed):
        assert_type(result.value, str)
    else:
        assert_type(result.reason, ScreenCancelReason)
