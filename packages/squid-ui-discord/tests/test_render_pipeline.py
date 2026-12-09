"""The render pipeline and the reserved-budget contract embedded regions rely on."""

import discord
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from squid_ui import PressEvent
from squid_ui.ext.discord import (
    V2_LIMITS as LIMITS,
)
from squid_ui.ext.discord import (
    ResourceCost,
    render_message,
    render_static,
)
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.limits import Axis
from squid_ui.ext.discord.primitives import (
    Button,
    Code,
    Footer,
    Heading,
    Lines,
    Panel,
    Row,
    Sep,
    Text,
)

# Each node may lose text the way the old native defaults allowed; text nodes may narrow that.
_policies = st.sampled_from(
    [
        lambda node: node.truncate(),
        lambda node: node.truncate(keep="tail"),
        lambda node: node.optional(),
        lambda node: node,
    ]
)
_content = st.text(max_size=1500)


@st.composite
def documents(draw) -> list:
    """Generate mixed text and container shapes with different allocation policies."""
    node = st.one_of(
        st.builds(
            lambda content, priority, permit: permit(Text(content, priority=priority)),
            _content,
            st.integers(-10, 10),
            _policies,
        ),
        st.builds(Heading, _content),
        st.builds(Footer, _content),
        st.builds(Code, _content, lang=st.sampled_from(["", "py"])),
        st.builds(Lines, st.lists(st.text(min_size=1, max_size=120), max_size=40).map(tuple)),
        st.builds(Sep),
        st.builds(lambda content: Panel(children=(Text(content), Sep())), _content),
    )
    return [entry.best_effort() for entry in draw(st.lists(node, max_size=6))]


class TestRenderMessage:
    def test_static_documents_reject_interactive_nodes(self):
        async def click(event: PressEvent) -> None: ...

        with pytest.raises(TypeError, match="mounted Discord frontend"):
            render_message([Row((Button(label="x", on_click=click, key="x"),))])

    def test_it_rejects_native_view_adoption(self):
        with pytest.raises(TypeError, match="unexpected keyword argument 'into'"):
            render_message([Text("hello")], into=discord.ui.LayoutView(timeout=None))  # type: ignore[call-arg]


@settings(deadline=None)
@given(documents(), st.integers(min_value=0, max_value=3900))
def test_reserved_text_is_held_back_from_the_budget(nodes, reserved):
    view = render_message(nodes, reservation=ResourceCost({Axis.DISPLAY_TEXT: reserved})).view
    assert sum(len(text) for text in sd.payload_texts(view)) <= LIMITS.total_text - reserved


def test_render_static_matches_render_message():
    nodes = [Heading("Heading"), Panel(children=(Text("details"), Sep())), Code("example")]
    assert render_static(nodes).layout.to_components() == render_message(nodes).view.to_components()


def test_a_reserved_budget_survives_nesting():
    # The host case: one card composed into a message whose other half the solver never sees.
    body = Panel(children=(Text("x" * 5000),)).truncate()
    assert (
        sum(
            len(text)
            for text in sd.payload_texts(
                render_message([body], reservation=ResourceCost({Axis.DISPLAY_TEXT: 1000})).view
            )
        )
        <= LIMITS.total_text - 1000
    )
