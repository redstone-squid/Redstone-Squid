"""Suspense and error boundaries keep the rest of a message usable while one part loads or fails."""

import asyncio
from typing import Any, override

import squid_ui as sl
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.delivery import DeliveryResult, handle_for
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import message_harness


class Slow(sl.Component[ComponentsV2Target]):
    def __init__(self, gate: asyncio.Event | None = None, *, fail: bool = False) -> None:
        self.gate = gate
        self.fail = fail
        self.loads = 0
        self.text = "pending"

    @override
    async def on_load(self) -> None:
        self.loads += 1
        if self.gate is not None:
            await self.gate.wait()
        if self.fail:
            raise ValueError("load failed")
        self.text = "loaded"

    @override
    def render(self) -> sl.LayoutNode:
        if self.text != "loaded":
            message = "rendered before its load finished"
            raise AssertionError(message)
        return sl.paragraph(self.text)


class Page(sl.Component[ComponentsV2Target]):
    def __init__(self, part: sl.Component[ComponentsV2Target]) -> None:
        self.part = part

    @override
    def render(self) -> sl.DocumentLike[ComponentsV2Target]:
        return (sl.paragraph("header"), self.part)


def suspended(child: sl.Component[ComponentsV2Target]) -> sl.Suspense[ComponentsV2Target]:
    return sl.Suspense(child, sl.paragraph("loading"))


async def send(panel: sl.Component[ComponentsV2Target]) -> tuple[MessageRoot[Any, Any], list[list[str]], Any]:
    """Deliver `panel`, returning the root, every sent view's texts, and the message harness."""
    message: Any = message_harness()
    sent: list[list[str]] = []

    async def destination(presentation: Any) -> DeliveryResult:
        sent.append(sd.payload_texts(presentation.layout))
        return DeliveryResult(message, handle_for(message))

    root = MessageRoot(panel, access=Everyone(), timeout=None)
    await root.send(destination)
    return root, sent, message


def edited(message: Any) -> list[list[str]]:
    return [sd.payload_texts(call.kwargs["view"]) for call in message.edit.await_args_list]


async def test_suspense_delivers_the_fallback_first_then_edits_in_the_loaded_child() -> None:
    gate = asyncio.Event()
    child = Slow(gate)
    message: Any = message_harness()
    root = MessageRoot(Page(suspended(child)), access=Everyone(), timeout=None)
    sent: list[list[str]] = []

    async def destination(presentation: Any) -> DeliveryResult:
        sent.append(sd.payload_texts(presentation.layout))
        gate.set()  # The load may only finish once the fallback is on screen.
        return DeliveryResult(message, handle_for(message))

    await root.send(destination)

    assert sent == [["header", "loading"]]
    assert edited(message)[-1] == ["header", "loaded"]
    assert child.loads == 1


async def test_suspense_shows_a_child_with_nothing_to_load_without_an_edit() -> None:
    class Ready(sl.Component[ComponentsV2Target]):
        @override
        def render(self) -> sl.LayoutNode:
            return sl.paragraph("ready")

    _, sent, message = await send(Page(suspended(Ready())))

    assert sent == [["header", "ready"]]
    assert edited(message) == []


async def test_a_suspended_load_failure_reaches_the_enclosing_error_boundary() -> None:
    def failed(boundary: sl.ErrorBoundary[Any, Any]) -> sl.LayoutNode:
        return sl.paragraph(f"failed: {boundary.error}")

    child = Slow(fail=True)
    _, sent, message = await send(Page(sl.ErrorBoundary(suspended(child), failed)))

    assert sent == [["header", "loading"]]
    assert edited(message)[-1] == ["header", "failed: load failed"]
    assert child.loads == 1


async def test_a_blocking_load_failure_below_a_boundary_still_delivers_the_message() -> None:
    def failed(boundary: sl.ErrorBoundary[Any, Any]) -> sl.LayoutNode:
        return sl.paragraph(f"failed: {boundary.error}")

    root, sent, _ = await send(Page(sl.ErrorBoundary(Slow(fail=True), failed)))

    assert sent == [["header", "failed: load failed"]]
    assert root.handle is not None
