"""Unit and property tests for the conform boundary gate."""

import discord
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from squid_ui.errors import LimitViolationError
from squid_ui.ext.discord import conform
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.conformance import conform_modal
from squid_ui.ext.discord.limits import LIMITS
from squid_ui.ext.discord.testing import assert_within_limits


class TestConformView:
    def test_strict_raises_on_violation(self):
        view = sd.layout_view(discord.ui.TextDisplay("x" * (LIMITS.total_text + 1)))
        with pytest.raises(LimitViolationError):
            conform(view, strict=True)

    def test_total_text_budget_trims_later_nodes_first(self):
        first = discord.ui.TextDisplay("a" * 3000)
        second = discord.ui.TextDisplay("b" * 3000)
        view = sd.layout_view(first, second)
        assert conform(view)
        assert first.content == "a" * 3000
        assert len(first.content) + len(second.content) <= LIMITS.total_text
        assert_within_limits(view)

    def test_option_values_stay_unique_enough_to_dispatch(self):
        # Values are cut without a marker; the index prefix keeps them distinct after the cut.
        select = discord.ui.Select()
        select.options = [discord.SelectOption(label="x", value=f"{index}:" + "v" * 150) for index in range(5)]
        view = sd.layout_view(sd.action_row(select))
        conform(view)
        values = [o.value for o in select.options]
        assert len(set(values)) == len(values)


class TestConformModal:
    def test_oversized_modal_is_clamped(self):
        modal = discord.ui.Modal(title="t" * 100, timeout=None)
        modal.add_item(
            discord.ui.Label(
                text="l" * 100,
                description="d" * 200,
                component=discord.ui.TextInput(label="i", default="v" * 5000, placeholder="p" * 200),
            )
        )
        assert conform_modal(modal)
        assert_within_limits(modal)


# --- Property tests ------------------------------------------------------------------------

_texts = st.lists(st.text(min_size=1, max_size=3000), max_size=5)
_labels = st.lists(st.text(max_size=200), max_size=4)
_options = st.lists(
    st.tuples(st.text(min_size=1, max_size=150), st.text(max_size=150)),
    max_size=30,
)


@st.composite
def views(draw) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView()
    for content in draw(_texts):
        view.add_item(discord.ui.TextDisplay(content))
    button_labels = draw(_labels)
    if button_labels:
        view.add_item(
            sd.action_row(
                *(discord.ui.Button(label=label or None, emoji=None if label else "x") for label in button_labels)
            )
        )
    option_specs = draw(_options)
    if option_specs:
        select = discord.ui.Select(placeholder=draw(st.one_of(st.none(), st.text(max_size=300))))
        select.options = [
            discord.SelectOption(label=label, value=f"{index}:{label}"[:150], description=description or None)
            for index, (label, description) in enumerate(option_specs)
        ]
        view.add_item(sd.action_row(select))
    return view


@settings(max_examples=30, deadline=None)
@given(views())
def test_conformed_views_always_fit(view: discord.ui.LayoutView):
    conform(view)
    assert_within_limits(view)
