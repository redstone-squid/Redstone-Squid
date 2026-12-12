"""The render pipeline and the reserved-budget contract embedded regions rely on."""

import discord
import pytest

from squid_ui import PressEvent
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.limits import LIMITS, Axis
from squid_ui.ext.discord.primitives import (
    Button,
    Code,
    Heading,
    Panel,
    Row,
    Sep,
    Text,
)
from squid_ui.ext.discord.rendering import render_message, render_static
from squid_ui.planning.resources import ResourceCost


class TestRenderMessage:
    def test_static_documents_reject_interactive_nodes(self):
        async def click(event: PressEvent) -> None: ...

        with pytest.raises(TypeError, match="mounted Discord frontend"):
            render_message([Row((Button(label="x", on_click=click, key="x"),))])

    def test_it_rejects_native_view_adoption(self):
        with pytest.raises(TypeError, match="unexpected keyword argument 'into'"):
            render_message([Text("hello")], into=discord.ui.LayoutView(timeout=None))  # type: ignore[call-arg]


def test_render_static_matches_render_message():
    nodes = [Heading("Heading"), Panel(children=(Text("details"), Sep())), Code("example")]
    assert render_static(nodes).layout.to_components() == render_message(nodes).view.to_components()


def test_a_reserved_budget_survives_nesting():
    available = 100
    body = Panel(children=(Text("x" * (available + 1)),)).truncate()
    reservation = ResourceCost({Axis.DISPLAY_TEXT: LIMITS.total_text - available})
    view = render_message([body], reservation=reservation).view
    assert 0 < sum(len(text) for text in sd.payload_texts(view)) <= available
