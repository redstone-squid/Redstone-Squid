"""Adopting unsent discord.py views into a MessageRoot that owns message delivery.

Legacy callbacks can still mutate their view and call edit_message(view=self). The interaction
proxy treats that call as a request to render the adopted view, leaving the root to make the
Discord edit. Tests also cover calls the proxy must refuse to keep that single writer.
"""

from typing import Any, override

import discord
import pytest

from squid_ui.authoring.semantic import Document
from squid_ui.content.assets import Asset, InlineAsset
from squid_ui.content.entity import EntityKind, EntityRef
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.adoption import AdoptionError, adopt
from squid_ui.ext.discord.messages.wiring import _EntityValues
from squid_ui.ext.discord.primitives import (
    Gallery,
    GalleryItem,
    Panel,
    Section,
    Thumbnail,
)
from squid_ui.ext.discord.testing import commit_render, delivered_to, interaction_harness, message_harness


class Paginator(discord.ui.View):
    """The canonical legacy view: mutate self, flip disabled, edit_message(view=self)."""

    def __init__(self, pages: int = 3) -> None:
        super().__init__(timeout=None)
        self.page = 0
        self.pages = pages
        self._sync()

    def _sync(self) -> None:
        self.previous.disabled = self.page == 0
        self.next.disabled = self.page == self.pages - 1

    @discord.ui.button(label="Previous", custom_id="prev")
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
        self.page -= 1
        self._sync()
        await interaction.response.edit_message(view=self)

    @discord.ui.button(label="Next", custom_id="next", style=discord.ButtonStyle.primary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
        self.page += 1
        self._sync()
        await interaction.response.edit_message(view=self)


def _mounted(view: discord.ui.View, **options: Any) -> tuple[MessageRoot, list[BaseException]]:
    """A committed mount around `view`, plus the list its error hook appends to."""
    errors: list[BaseException] = []
    message_root = MessageRoot(adopt(view, **options), access=Everyone(), timeout=None, on_error=_record(errors))
    commit_render(message_root)
    return message_root, errors


def _mounted_layout(view: discord.ui.LayoutView, **options: Any) -> tuple[MessageRoot, list[BaseException]]:
    errors: list[BaseException] = []
    message_root = MessageRoot(adopt(view, **options), access=Everyone(), timeout=None, on_error=_record(errors))
    commit_render(message_root)
    return message_root, errors


# --- what "unsent" tests ------------------------------------------------------------------


async def test_a_dispatching_view_refuses_because_discord_routes_its_clicks() -> None:
    view = Paginator()
    # What `_start_listening_from_store` leaves behind when a view is sent. `View.message` is a
    # convention discord.py never sets, so this is the only framework-owned signal.
    view.is_dispatching = lambda: True

    with pytest.raises(AdoptionError, match="already dispatching"):
        adopt(view)


def test_layout_view_preserves_nested_media_and_assets() -> None:
    layout = discord.ui.LayoutView(timeout=None)
    layout.add_item(
        discord.ui.Container(
            discord.ui.Section(
                discord.ui.TextDisplay("description"),
                accessory=discord.ui.Thumbnail("https://example.invalid/thumb.png", spoiler=True),
            ),
            discord.ui.MediaGallery(
                discord.MediaGalleryItem("attachment://gallery.png", description="gallery", spoiler=True),
            ),
        )
    )
    asset = Asset("gallery", "gallery.png", "image/png", InlineAsset(b"bytes"))

    document = adopt(layout, assets=(asset,)).render()

    assert isinstance(document, Document)
    panel = document.children[0]
    assert isinstance(panel, Panel)
    assert isinstance(panel.children[0], Section)
    assert isinstance(panel.children[0].accessory, Thumbnail)
    assert panel.children[0].accessory.spoiler is True
    assert isinstance(panel.children[1], Gallery)
    assert isinstance(panel.children[1].items[0], GalleryItem)
    assert panel.children[1].items[0].url == "attachment://gallery.png"
    assert document.assets == (asset,)


async def test_layout_view_dispatches_original_callback_and_reconstructs_the_tree() -> None:
    layout = discord.ui.LayoutView(timeout=None)
    text = discord.ui.TextDisplay("before")
    button = discord.ui.Button(label="Run", custom_id="run")

    async def callback(interaction: discord.Interaction) -> None:
        text.content = "after"
        button.disabled = True
        await interaction.response.edit_message(view=layout)

    button.callback = callback
    layout.add_item(discord.ui.Container(text, discord.ui.ActionRow(button)))
    message_root, errors = _mounted_layout(layout)
    interaction = interaction_harness()

    await message_root.dispatch("run", interaction)

    assert not errors
    assert text.content == "after"
    response = interaction.response.edit_message
    assert response.await_count == 1
    drawn = response.await_args.kwargs["view"]
    assert [item.content for item in drawn.walk_children() if isinstance(item, discord.ui.TextDisplay)] == ["after"]
    assert [item.disabled for item in drawn.walk_children() if isinstance(item, discord.ui.Button)] == [True]


# --- translation --------------------------------------------------------------------------


# --- keys ---------------------------------------------------------------------------------


async def test_duplicate_keys_refuse_rather_than_sharing_a_handler() -> None:
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label="one", custom_id="same"))
    view.add_item(discord.ui.Button(label="two", custom_id="same"))

    with pytest.raises(AdoptionError, match="share the key"):
        adopt(view)


# --- the canonical paginator ---------------------------------------------------------------


async def test_the_paginator_re_renders_and_disables_with_no_http_of_its_own() -> None:
    view = Paginator()
    message_root, errors = _mounted(view)
    interaction = interaction_harness()

    await message_root.dispatch("next", interaction)

    assert view.page == 1
    # Exactly one edit reached Discord, and the mount made it. Two would mean the legacy object
    # wrote the message itself, which is the failure adoption exists to prevent.
    assert interaction.response.edit_message.await_count == 1
    drawn = interaction.response.edit_message.await_args.kwargs["view"]
    buttons = [item for item in drawn.walk_children() if isinstance(item, discord.ui.Button)]
    assert [button.label for button in buttons] == ["Previous", "Next"]
    assert [button.disabled for button in buttons] == [False, False]

    await message_root.dispatch("next", interaction_harness())

    assert view.page == 2
    assert view.next.disabled


async def test_a_string_selects_values_reach_the_legacy_callback() -> None:
    seen: list[list[str]] = []

    class Picker(discord.ui.View):
        @discord.ui.select(
            custom_id="pick",
            options=[discord.SelectOption(label="a"), discord.SelectOption(label="b")],
        )
        async def pick(self, interaction: discord.Interaction, select: discord.ui.Select[Any]) -> None:
            seen.append(list(select.values))
            await interaction.response.edit_message(view=self)

    message_root, errors = _mounted(Picker())

    await message_root.dispatch("pick", interaction_harness(), ["b"])

    assert seen == [["b"]]


async def test_an_entity_selects_resolved_objects_reach_the_legacy_callback() -> None:
    seen: list[list[object]] = []

    class Picker(discord.ui.View):
        @discord.ui.select(cls=discord.ui.UserSelect, custom_id="who")
        async def who(self, interaction: discord.Interaction, select: discord.ui.UserSelect[Any]) -> None:
            seen.append(list(select.values))
            await interaction.response.edit_message(view=self)

    message_root, errors = _mounted(Picker())
    member = discord.Object(id=5)

    await message_root.dispatch(
        "who", interaction_harness(), _EntityValues((EntityRef(EntityKind.USER, 5),), (member,))
    )

    assert seen == [[member]]


# --- the proxy's refusals -------------------------------------------------------------------


# --- the proxy's translations ---------------------------------------------------------------


# --- view-level API ---------------------------------------------------------------------------


async def test_a_refusing_interaction_check_still_reports_mutation_and_finishes() -> None:
    class Guarded(discord.ui.View):
        @override
        async def interaction_check(self, interaction: discord.Interaction) -> bool:
            self.go.disabled = True
            self.stop()
            return False

        @discord.ui.button(label="go", custom_id="go")
        async def go(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
            raise AssertionError("the item callback must not run")

    view = Guarded()
    message_root, errors = _mounted(view)

    await message_root.dispatch("go", interaction_harness())

    button = view.children[0]
    assert isinstance(button, discord.ui.Button)
    assert button.disabled
    assert message_root.finished
    assert errors == []


# --- the modal round-trip ----------------------------------------------------------------------


async def test_a_modal_submit_refreshes_the_message_root_and_issues_no_edit_of_its_own() -> None:
    class Renaming(discord.ui.Modal, title="Rename"):
        field: discord.ui.TextInput[Any] = discord.ui.TextInput(label="name")

        def __init__(self, view: Named) -> None:
            super().__init__()
            self.owner = view

        @override
        async def on_submit(self, interaction: discord.Interaction) -> None:
            self.owner.name = "renamed"
            await interaction.response.edit_message(view=self.owner)

    class Named(discord.ui.View):
        def __init__(self) -> None:
            super().__init__(timeout=None)
            self.name = "original"

        @discord.ui.button(label="rename", custom_id="rename")
        async def rename(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
            await interaction.response.send_modal(Renaming(self))

    view = Named()
    message_root = MessageRoot(adopt(view), access=Everyone(), timeout=None)
    await message_root.send(delivered_to(message_harness()))
    press = interaction_harness()

    await message_root.dispatch("rename", press)

    modal = press.response.send_modal.await_args.args[0]
    submit = interaction_harness()
    await modal.on_submit(submit)

    assert view.name == "renamed"
    # The modal's own `edit_message(view=self.owner)` performed no HTTP; the submit was only
    # acknowledged, and the mount redrew through its own handle.
    assert submit.response.edit_message.await_count == 0
    assert submit.response.defer.await_count == 1


# --- the drawn result --------------------------------------------------------------------------


def _record(errors: list[BaseException]) -> Any:
    async def hook(interaction: Any, error: BaseException, context: str) -> None:
        errors.append(error)

    return hook
