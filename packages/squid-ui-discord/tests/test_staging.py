"""Facade-level staging and command invocation helpers."""

from typing import Self, cast, override

import discord
import pytest
from discord.ext import commands

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid_ui.ext.discord import Cog, Owner, Request, ResponseSpec, ScopeKind, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import ContextHarness, InteractionHarness


class Editor(Screen[None, object]):
    policy = ResponseSpec(audience="personal", session=SessionSpec("editor", scope=ScopeKind.USER_GUILD))
    count: int = ui.state(0)
    name: str = ui.state("Old")

    @override
    def render(self) -> ui.LayoutNode:
        form = ui.forms.FormSpec("Rename", (ui.forms.TextField(key="name", label="Name"),))
        return ui.stack(
            ui.paragraph(f"{self.name}: {self.count}"),
            ui.actions(ui.action("Add", self.add, key="editor.add"), key="editor.actions", overflow="menu"),
            ui.choices(
                ui.choice("Redstone", key="redstone"),
                ui.choice("Slime", key="slime"),
                ui.choice("Piston", key="piston"),
                ui.choice("Observer", key="observer"),
                ui.choice("Comparator", key="comparator"),
                ui.choice("Repeater", key="repeater"),
                on_change=self.filter,
                key="editor.filter",
            ),
            ui.form_trigger("Rename", form, key="editor.rename", on_submit=self.rename),
        )

    async def add(self, _event: ui.PressEvent) -> None:
        self.count += 1

    async def filter(self, event: ui.ChoiceEvent) -> None:
        self.count += len(event.selected)

    async def rename(self, event: ui.SubmitEvent) -> None:
        self.name = cast(str, event.values["name"])


async def test_stage_drives_facade_dispatch_and_forms_by_semantic_key() -> None:
    owner = object()
    screen = Editor()

    async with sd.testing.stage(screen, owner=owner, user_id=7) as staged:
        assert staged.result.component is screen
        assert staged.session is not None
        assert staged.root.access == Owner(7)
        assert staged.texts() == ["Old: 0"]
        assert staged.control("editor.add").label == "Add"

        denied = await staged.press("editor.add", user_id=8)
        assert denied.response.send_message.await_count == 1
        assert screen.count == 0

        await staged.press("add")
        await staged.select("filter", ["redstone"])
        form = await staged.press("rename", expect="form")
        form.assert_within_limits()
        await form.submit({"name": "New name"})

        assert staged.texts() == ["New name: 2"]
        staged.assert_within_limits()

    assert staged.root.finished


async def test_press_requires_a_modal_only_when_expected() -> None:
    async with sd.testing.stage(Editor()) as staged:
        with pytest.raises(AssertionError, match="did not open exactly one modal"):
            await staged.press("add", expect="form")
        form = await staged.press(selector='Button[label="Rename"]', expect="form")
        await form.submit({"name": "First"})
        form = await staged.press(staged.control("rename"), expect="form")
        await form.submit({"name": "Second"})
        assert staged.texts() == ["Second: 1"]


def _installed_bot() -> commands.Bot:
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
    bot.ui = sd.install(bot)  # type: ignore[attr-defined]
    return bot


class Commands(Cog[commands.Bot]):
    def __init__(self, bot: commands.Bot) -> None:
        super().__init__(bot)
        self.request: Request[Self] | None = None

    @sd.command(defer="private")
    async def inspect(self, request: Request[Self], build_id: int) -> str:
        self.request = request
        return f"Build {build_id}"

    @sd.hybrid_command()
    async def prefix(self, request: Request[Self]) -> str:
        self.request = request
        return "Prefix"


async def test_invoke_uses_the_real_slash_and_prefix_wrappers() -> None:
    cog = Commands(_installed_bot())

    slash = await sd.testing.invoke(type(cog).inspect, 42, owner=cog, user_id=9)
    assert isinstance(slash, InteractionHarness)
    assert cog.request is not None and cog.request.user.id == 9
    slash.edit_original_response.assert_awaited_once()

    prefix = await sd.testing.invoke(type(cog).prefix, owner=cog, user_id=10, source="context")
    assert isinstance(prefix, ContextHarness)
    assert cog.request is not None and cog.request.user.id == 10
    prefix.send.assert_awaited_once()


async def test_control_lookup_prefers_full_keys_and_requires_unique_suffixes() -> None:
    class Parent(Editor):
        @override
        def render(self) -> ui.LayoutNode:
            return ui.actions(
                ui.action("Add directly", self.add, key="add"),
                ui.action("Add to first", self.add, key="first.editor.add"),
                ui.action("Add to second", self.add, key="second.editor.add"),
                key="actions",
                overflow="menu",
            )

    async with sd.testing.stage(Editor()) as staged:
        assert staged.control("add").key == "editor.add"
        assert staged.control("editor.add").key == "editor.add"
        with pytest.raises(KeyError, match="no rendered control 'missing'"):
            staged.control("missing")
        with pytest.raises(KeyError, match=r"no rendered control 'ditor\.add'"):
            staged.control("ditor.add")

    async with sd.testing.stage(Parent()) as staged:
        assert staged.control("add").key == "add"
        with pytest.raises(KeyError, match=r"ambiguous control .*first\.editor\.add, second\.editor\.add"):
            staged.control("editor.add")
        assert staged.control("second.editor.add").label == "Add to second"


async def test_visibility_tracks_delivered_controls_and_text_displays() -> None:
    class Panel(Editor):
        @override
        def render(self) -> ui.LayoutNode:
            return ui.stack(
                ui.paragraph("First line"),
                ui.paragraph("Second line"),
                ui.actions(
                    ui.action("Add", self.add, key="editor.add", available=self.count == 0),
                    key="actions",
                    overflow="menu",
                ),
            )

    async with sd.testing.stage(Panel()) as staged:
        assert staged.has_text("irst")
        assert not staged.has_text("line\nSecond")
        assert not staged.has_text("Add")
        assert not staged.is_visible("missing")
        assert not staged.is_enabled("missing")
        assert not staged.is_enabled(selector='Button[label="Missing"]')
        add = staged.control("add")
        assert staged.is_enabled(add)
        assert staged.is_enabled(selector='Button[label="Add"]')
        await staged.press(add)
        assert not staged.is_visible(add)
        assert not staged.is_enabled(add)
        assert staged.is_visible("add")
        assert not staged.is_enabled("add")
        assert staged.is_visible(selector='Button[label="Add"]')
        assert not staged.is_enabled(selector='Button[label="Add"]')


async def test_long_semantic_keys_survive_native_id_shortening() -> None:
    namespace = "nested-component-" * 5

    class Parent(Screen):
        def __init__(self) -> None:
            self.editor = Editor()

        @override
        def render(self) -> ui.LayoutNode[ComponentsV2Target, Request]:
            return self.editor.keyed(namespace)

    parent = Parent()
    async with sd.testing.stage(parent) as staged:
        control = staged.control("editor.add")
        assert control.key == f"{namespace}.editor.add"
        assert len(control.custom_id) <= 100
        await staged.press(control)
        assert staged.control("editor.add").custom_id != control.custom_id
        with pytest.raises(KeyError, match="captured control"):
            await staged.press(control)
        assert parent.editor.count == 1


class SubmissionModal(discord.ui.Modal):
    def __init__(self) -> None:
        super().__init__(title="Edit", custom_id="modal-root")
        self.submissions = 0

    @override
    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.submissions += 1


@pytest.mark.parametrize(
    ("kind", "value", "expected"),
    [
        ("text", 42, "42"),
        ("radio", ["one"], "one"),
        ("radio", [], None),
        ("checkbox", True, True),
        ("select", [1], ["1"]),
        ("checkboxes", ["one"], ["one"]),
    ],
)
async def test_staged_form_populates_labelled_inputs_once(kind: str, value: object, expected: object) -> None:
    match kind:
        case "text":
            item = discord.ui.TextInput(custom_id="field")
        case "radio":
            item = discord.ui.RadioGroup(
                custom_id="field", options=[discord.RadioGroupOption(label="One", value="one")]
            )
        case "checkbox":
            item = discord.ui.Checkbox(custom_id="field")
        case "select":
            item = discord.ui.Select(custom_id="field", options=[discord.SelectOption(label="One", value="1")])
        case _:
            item = discord.ui.CheckboxGroup(
                custom_id="field", options=[discord.CheckboxGroupOption(label="One", value="one")]
            )
    modal = SubmissionModal()
    modal.add_item(discord.ui.Label(text="Field", component=item))
    async with discord.Client(intents=discord.Intents.none()) as client:
        form = sd.testing.StagedForm(modal, client=client, user_id=7)
        await form.submit({"field": value})
        actual = item.values if isinstance(item, discord.ui.Select | discord.ui.CheckboxGroup) else item.value
        assert actual == expected
        assert modal.submissions == 1
        with pytest.raises(RuntimeError, match="already submitted"):
            await form.submit({"field": value})


async def test_staged_form_rejects_modal_and_unknown_ids_and_keeps_first_duplicate() -> None:
    modal = SubmissionModal()
    first = discord.ui.TextInput(custom_id="field")
    second = discord.ui.TextInput(custom_id="field")
    modal.add_item(discord.ui.Label(text="First", component=first))
    modal.add_item(discord.ui.Label(text="Second", component=second))
    async with discord.Client(intents=discord.Intents.none()) as client:
        form = sd.testing.StagedForm(modal, client=client, user_id=7)
        for unknown in ("modal-root", "missing"):
            with pytest.raises(KeyError, match="no fields"):
                await form.submit({unknown: "ignored"})
        assert modal.submissions == 0
        await form.submit({"field": "first only"})
        assert first.value == "first only"
        assert second.value == ""
        assert modal.submissions == 1
