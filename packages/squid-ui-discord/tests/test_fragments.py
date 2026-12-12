"""Squid regions contributed to a host-owned Components V2 view."""

from typing import override

import discord
import pytest

from squid_ui.errors import ExistingLayoutError
from squid_ui.ext.discord import contribute, primitives
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.fragments import StaleReservationError, fragment


def _text(content: str) -> list:
    return [primitives.Text(content).truncate()]


class TestContribute:
    def test_places_the_fragment_then_the_trailing_items(self):
        host = sd.layout_view(discord.ui.TextDisplay("header"))
        controls = sd.action_row(discord.ui.Button(label="ok", custom_id="ok"))
        contribute(_text("body"), to=host, followed_by=(controls,))
        kinds = [type(child).__name__ for child in host.children]
        assert kinds == ["TextDisplay", "TextDisplay", "ActionRow"]
        assert host.children[2] is controls


class TestPreflight:
    def test_duplicate_custom_ids_fail_before_mutation(self):
        host = sd.layout_view(sd.action_row(discord.ui.Button(label="a", custom_id="dup")))
        before = list(host.children)
        with pytest.raises(ExistingLayoutError, match="already used"):
            contribute(
                _text("body"), to=host, followed_by=(sd.action_row(discord.ui.Button(label="b", custom_id="dup")),)
            )
        assert list(host.children) == before

    def test_a_changed_host_invalidates_the_plan(self):
        host = sd.layout_view(discord.ui.TextDisplay("header"))
        planned = fragment(_text("body"), alongside=host)
        host.add_item(discord.ui.TextDisplay("surprise"))
        with pytest.raises(StaleReservationError):
            planned.attach(host)

    def test_rollback_leaves_the_host_untouched_and_the_fragment_usable(self):
        class Hostile(discord.ui.LayoutView):
            def __init__(self):
                super().__init__(timeout=None)
                self.armed = False

            @override
            def add_item(self, item):
                if self.armed:
                    message = "no"
                    raise RuntimeError(message)
                return super().add_item(item)

        host = Hostile()
        host.add_item(discord.ui.TextDisplay("header"))
        planned = fragment(_text("body"), alongside=host)
        host.armed = True
        with pytest.raises(RuntimeError):
            planned.attach(host)
        assert [type(child).__name__ for child in host.children] == ["TextDisplay"]

        host.armed = False
        attached = planned.attach(host)
        assert len(host.children) == 2
        assert attached.items


class TestAttachedFragment:
    def test_removal_is_identity_based(self):
        host = sd.layout_view(discord.ui.TextDisplay("header"))
        attached = contribute(_text("body"), to=host)
        # A host replacement carrying the same content must survive removal.
        host.add_item(discord.ui.TextDisplay("body"))
        attached.remove()
        assert [child.content for child in host.children if isinstance(child, discord.ui.TextDisplay)] == [
            "header",
            "body",
        ]
