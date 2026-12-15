"""Pyrefly fixture pinning owner, request, and outcome inference."""

from collections.abc import Mapping
from typing import Any, Self, assert_type, override

import discord
from discord import app_commands
from discord.ext import commands

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid_ui.ext.discord import Cog, DiscordUIRuntime, Group, MessageRoot, Request, ResponseResult, Scope, Screen
from squid_ui.interactions.forms import Form, FormResult, IntField, TextField


class Panel(Screen[None, object]):
    @override
    def render(self) -> ui.LayoutNode:
        return ui.paragraph("Panel")


class Builds(Cog[commands.Bot]):
    tools = Group(name="tools", description="Tools", defer="private")

    @sd.command(defer="private", description="Show a build")
    async def build(self, request: Request[Self], build_id: int) -> Panel:
        assert_type(request.owner, Self)
        assert_type(request.interaction, discord.Interaction[discord.Client] | None)
        return Panel()

    @tools.command(name="ping")
    async def ping(self, request: Request[Self]) -> str:
        return "Pong"

    @sd.hybrid_command(aliases=["p"])
    async def prefix(self, request: Request[Self]) -> str:
        return "Prefix"

    @sd.prefix_command(name="text-only", hidden=True)
    async def text_only(self, request: Request[Self]) -> str:
        return "Text only"

    @sd.context_menu(name="Inspect", default_permissions=discord.Permissions(manage_messages=True))
    async def inspect(self, request: Request[Self], target: discord.Message) -> None:
        await request.respond("Inspected")


def declarations_are_native(cog: Builds) -> None:
    build: app_commands.Command[Builds, ..., None] = cog.build
    prefix: commands.HybridCommand[Builds, ..., None] = cog.prefix
    text_only: commands.Command[Builds, ..., None] = cog.text_only
    assert_type(cog.tools, Group)
    assert_type(build.binding, Builds | None)
    assert_type(prefix.cog, Builds)
    assert_type(text_only.cog, Builds)


@sd.command(unknown_future_kwarg=True)
async def free(request: Request, value: int) -> str:
    assert_type(request.owner, Any)
    return str(value)


async def facade_inference(
    runtime: DiscordUIRuntime[commands.Bot],
    cog: Builds,
    interaction: discord.Interaction[commands.Bot],
    event: ui.PressEvent,
) -> None:
    scope = runtime.scope(cog)
    assert_type(scope, Scope[Builds, commands.Bot])

    request = await scope.request(interaction)
    assert_type(request, Request[Builds, commands.Bot])
    assert_type(request.owner, Builds)

    outcome = await request.respond(Panel())
    assert_type(outcome, ResponseResult[Panel])

    click = await sd.request(event)
    assert_type(click, Request[Any])
    assert_type(click.root, MessageRoot | None)

    runtime.respond(interaction, "wrong owner")  # pyright: ignore[reportAttributeAccessIssue]  # pyrefly: ignore[missing-attribute]


class Details(Form):
    title = "Details"
    amount = IntField()
    note = TextField(required=False)


async def typed_form(request: Request) -> None:
    async def submit(interaction: discord.Interaction, form: Details) -> None:
        assert_type(form.amount, int)
        assert_type(form.note, str | None)

    async def invalid(interaction: discord.Interaction, result: FormResult) -> None:
        assert_type(result.attempted, Mapping[str, object])

    await request.form(Details(), on_submit=submit, on_invalid=invalid)
