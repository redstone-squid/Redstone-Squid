"""Squid regions contributed to a host-owned Components V2 view."""

import io
from typing import override

import discord
import pytest

import squid_ui.ext.discord
from squid_ui.authoring.semantic import Document
from squid_ui.content.assets import Asset, InlineAsset
from squid_ui.errors import ExistingLayoutError, LayoutInvariantError
from squid_ui.ext.discord import ComponentsV2Target, Request, contribute, primitives
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.fragments import FragmentOwnershipError, StaleReservationError, fragment
from squid_ui.ext.discord.inspection import audit
from squid_ui.ext.discord.limits import LIMITS, Axis
from squid_ui.ext.discord.rendering.controls import RoutedItem
from squid_ui.planning.resources import ResourceCost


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

    def test_the_validated_view_is_the_final_view(self):
        # The whole point of followed_by: the trailing row is costed before anything moves,
        # so what preflight proved legal is what the host will send.
        host = sd.layout_view(discord.ui.TextDisplay("h" * 1000))
        controls = sd.action_row(*(discord.ui.Button(label="b", custom_id=f"b{index}") for index in range(5)))
        contribute(_text("x" * 5000), to=host, followed_by=(controls,))
        assert audit(host).ok
        assert host.content_length() <= LIMITS.total_text

    def test_the_fragment_shrinks_for_items_that_do_not_exist_yet(self):
        host = sd.layout_view(discord.ui.TextDisplay("h" * 1000))
        trailing = discord.ui.TextDisplay("t" * 500)
        contribute(_text("x" * 5000), to=host, followed_by=(trailing,))
        assert host.content_length() <= LIMITS.total_text

    def test_reserve_covers_resources_no_item_describes(self):
        host = sd.layout_view()
        contribute(_text("x" * 5000), to=host, reserve=ResourceCost({Axis.DISPLAY_TEXT: 3000}))
        assert host.content_length() <= LIMITS.total_text - 3000

    def test_host_items_are_never_touched(self):
        header = discord.ui.TextDisplay("header")
        host = sd.layout_view(header)
        contribute(_text("body"), to=host)
        assert host.children[0] is header
        assert header.content == "header"

    def test_degradation_is_reported_through(self):
        host = sd.layout_view(discord.ui.TextDisplay("h" * 3000))
        attached = contribute(_text("x" * 5000), to=host)
        assert attached.report.events


class TestPreflight:
    def test_an_already_invalid_host_is_refused_before_planning(self):
        host = sd.layout_view(discord.ui.TextDisplay("x" * (LIMITS.total_text + 1)))
        with pytest.raises(ExistingLayoutError):
            contribute(_text("body"), to=host)

    def test_duplicate_custom_ids_fail_before_mutation(self):
        host = sd.layout_view(sd.action_row(discord.ui.Button(label="a", custom_id="dup")))
        before = list(host.children)
        with pytest.raises(ExistingLayoutError, match="already used"):
            contribute(
                _text("body"), to=host, followed_by=(sd.action_row(discord.ui.Button(label="b", custom_id="dup")),)
            )
        assert list(host.children) == before

    def test_attachment_capacity_counts_host_and_fragment(self):
        host = sd.layout_view()
        with pytest.raises(ExistingLayoutError, match="attachments"):
            contribute(_text("body"), to=host, attachments=LIMITS.attachments + 1)

    def test_a_changed_host_invalidates_the_plan(self):
        host = sd.layout_view(discord.ui.TextDisplay("header"))
        planned = fragment(_text("body"), alongside=host)
        host.add_item(discord.ui.TextDisplay("surprise"))
        with pytest.raises(StaleReservationError):
            planned.attach(host)

    def test_an_item_owned_by_another_view_is_refused(self):
        other = sd.layout_view()
        trailing = discord.ui.TextDisplay("elsewhere")
        other.add_item(trailing)
        with pytest.raises(FragmentOwnershipError, match="another view"):
            contribute(_text("body"), to=sd.layout_view(), followed_by=(trailing,))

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


class TestInteractionBoundary:
    def test_routed_controls_are_allowed(self):
        host = sd.layout_view()
        routed = RoutedItem(label="go", custom_id="r:go")
        contribute(_text("body"), to=host, followed_by=(sd.action_row(routed),))
        assert routed in list(host.walk_children())

    def test_a_dispatchable_native_item_is_refused(self):
        native = squid_ui.ext.discord.target.NativeItem(
            lambda: sd.action_row(discord.ui.Button(label="local", custom_id="local")),
            fallback=primitives.Text("fallback"),
        )
        with pytest.raises(FragmentOwnershipError, match="does not own"):
            fragment([native], alongside=sd.layout_view())

    def test_a_native_display_item_is_fine(self):
        native = squid_ui.ext.discord.target.NativeItem(
            lambda: discord.ui.TextDisplay("native"),
            fallback=primitives.Text("fallback"),
        )
        planned = fragment([native], alongside=sd.layout_view())
        assert planned.items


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

    def test_files_are_repeatable_and_fresh(self):
        host = sd.layout_view()
        asset = Asset("report", "report.txt", "text/plain", InlineAsset(b"report bytes"))
        document = Document[ComponentsV2Target, Request](
            (primitives.File("report", "report.txt", "text/plain"),), assets=(asset,)
        )
        attached = contribute(document, to=host)
        first, second = attached.build_files(), attached.attachments()
        assert [file.filename for file in first] == ["report.txt"]
        assert [file.filename for file in second] == ["report.txt"]
        assert first[0] is not second[0]
        assert first[0].fp.read() == second[0].fp.read() == b"report bytes"

    def test_host_files_cannot_shadow_fragment_assets(self):
        asset = Asset("report", "report.txt", "text/plain", InlineAsset(b"fragment"))
        document = Document[ComponentsV2Target, Request](
            (primitives.File("report", "report.txt", "text/plain"),), assets=(asset,)
        )
        attached = contribute(document, to=sd.layout_view())
        host = discord.File(io.BytesIO(b"host"), filename="report.txt")
        try:
            with pytest.raises(LayoutInvariantError, match="share filename"):
                attached.attachments((host,))
        finally:
            host.close()

    def test_attaching_twice_is_refused(self):
        planned = fragment(_text("body"), alongside=sd.layout_view())
        planned.attach(sd.layout_view())
        with pytest.raises(FragmentOwnershipError, match="already been placed"):
            planned.attach(sd.layout_view())

    def test_staleness_is_observable_after_the_fact(self):
        host = sd.layout_view()
        attached = contribute(_text("body"), to=host)
        assert not attached.stale()
        host.add_item(discord.ui.TextDisplay("host moved on"))
        assert attached.stale()


class TestRelease:
    def test_hands_over_items_for_manual_placement(self):
        planned = fragment(_text("body"), alongside=sd.layout_view())
        items = planned.release()
        host = sd.layout_view()
        host.add_item(discord.ui.TextDisplay("header"))
        for item in items:
            host.add_item(item)
        assert len(host.children) == 2

    def test_released_fragments_cannot_also_be_attached(self):
        planned = fragment(_text("body"), alongside=sd.layout_view())
        planned.release()
        with pytest.raises(FragmentOwnershipError):
            planned.attach(sd.layout_view())


def test_a_fragment_never_exceeds_whole_document_planning():
    """The combined result must obey the same limits as composing everything at once."""
    body = "x" * 6000
    whole = squid_ui.ext.discord.rendering.render_message(
        [primitives.Text("header"), primitives.Text(body).truncate()]
    ).view

    host = sd.layout_view(discord.ui.TextDisplay("header"))
    contribute([primitives.Text(body).truncate()], to=host)

    assert host.content_length() <= whole.content_length()
    assert len(list(host.walk_children())) <= LIMITS.total_components
    assert audit(host).ok
