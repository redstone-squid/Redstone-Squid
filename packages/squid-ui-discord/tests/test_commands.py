"""Command decorators that inject a request and return discord.py's own objects."""

from typing import Any, Self, cast, override

import discord
import pytest
from discord import app_commands
from discord.ext import commands

import squid_ui.ext.discord as sd
from squid_i18n import tr
from squid_ui.ext.discord import Choice, Cog, Config, Group, Option, Request
from squid_ui.ext.discord.commands import to_locale_str
from squid_ui.ext.discord.testing import ContextHarness, InteractionHarness
from squid_ui.interactions.forms import FormSpec, TextField


def installed_bot(config: Config | None = None) -> commands.Bot:
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
    cast(Any, bot).ui = sd.install(bot, config)
    return bot


def interaction_for(bot: commands.Bot, *, user_id: int = 7) -> InteractionHarness:
    return InteractionHarness(user_id=user_id, client=bot)


async def run(command: object, *args: object) -> None:
    """Invoke the wrapped callback directly, with its binding and native source supplied by the caller.

    This helper does not run discord.py's command checks.
    """
    await cast(Any, command).callback(*args)


class Builds(Cog[commands.Bot]):
    def __init__(self, bot: commands.Bot) -> None:
        super().__init__(bot)
        self.request: Request[Self] | None = None

    @sd.command(defer="private")
    async def build(self, request: Request[Self], build_id: int) -> str:
        self.request = request
        return f"Build {build_id}"

    @sd.hybrid_command()
    async def prefix(self, request: Request[Self]) -> str:
        self.request = request
        return "Prefix"

    @sd.prefix_command(name="text-only", aliases=["t"], hidden=True)
    async def text_only(self, request: Request[Self]) -> str:
        self.request = request
        return "Text only"

    @sd.autocomplete()
    async def choices(self, request: Request[Self], current: str) -> list[tuple[str, str]]:
        assert request.owner is self
        return [(f"{current} {index}", str(index)) for index in range(30)]


def test_prefix_command_preserves_parameter_display_metadata() -> None:
    @sd.prefix_command()
    async def lookup(
        request: Request[Any],
        build_id: int = commands.parameter(default=42, displayed_name="build", description="Build ID"),
    ) -> None:
        pass

    assert lookup.signature == "[build=42]"
    assert lookup.params["build_id"].description == "Build ID"


async def test_hybrid_command_answers_a_prefix_context() -> None:
    bot = installed_bot()
    cog = Builds(bot)
    context = ContextHarness(bot=bot)

    assert isinstance(cog.prefix, commands.HybridCommand)
    await run(cog.prefix, cog, context.source)

    assert cog.request is not None
    assert cog.request.owner is cog
    context.send.assert_awaited_once()


async def test_autocomplete_normalizes_and_limits_choices() -> None:
    bot = installed_bot()
    cog = Builds(bot)
    interaction = interaction_for(bot)

    choices = await cog.choices(interaction.source, "redstone")

    assert len(choices) == 25
    assert choices[0] == app_commands.Choice(name="redstone 0", value="0")


class Forms(Cog[commands.Bot]):
    @sd.command()
    async def open(self, request: Request[Self]) -> None:
        async def submit(current: discord.Interaction, values: dict[str, object]) -> None:
            await current.response.send_message(str(values["name"]))

        spec = FormSpec("Edit", (TextField(key="name", label="Name", default="Ada"),))
        await request.form(spec, on_submit=submit)


async def test_command_form_delivers_the_submission() -> None:
    bot = installed_bot()
    cog = Forms(bot)
    interaction = interaction_for(bot)

    await run(cog.open, cog, interaction.source)

    assert len(interaction.modals) == 1
    assert not interaction.sends
    submission = interaction_for(bot)
    modal = interaction.modals[0].args[0]
    assert isinstance(modal, discord.ui.Modal)
    await modal.on_submit(submission.source)
    submission.response.send_message.assert_awaited_once_with("Ada")


class Grouped(Cog[commands.Bot]):
    admin = Group(name="admin", description="Administration", defer="public")

    def __init__(self, bot: commands.Bot) -> None:
        super().__init__(bot)
        self.request: Request[Self] | None = None

    @admin.command(name="inherits")
    async def inherits(self, request: Request[Self]) -> str:
        self.request = request
        return "Inherited"

    @admin.command(name="overrides", defer="private")
    async def overrides(self, request: Request[Self]) -> str:
        self.request = request
        return "Overridden"


async def test_a_member_policy_overrides_its_group() -> None:
    bot = installed_bot()
    cog = Grouped(bot)
    interaction = interaction_for(bot)
    interaction.command = cog.overrides

    await run(cog.overrides, cog, interaction.source)

    assert interaction.response.defer.await_args.kwargs == {"ephemeral": True, "thinking": True}


class Menus(Cog[commands.Bot]):
    def __init__(self, bot: commands.Bot) -> None:
        super().__init__(bot)
        self.target: object | None = None

    @sd.context_menu(
        name=to_locale_str(tr(t"test-inspect-build = Inspect build")),
        defer="public",
        default_permissions=discord.Permissions(manage_messages=True),
    )
    async def inspect(self, request: Request[Self], target: discord.Message) -> str:
        assert request.owner is self
        self.target = target
        return "Inspected"


async def test_context_menu_is_registered_invoked_and_removed_with_cog() -> None:
    bot = installed_bot()
    cog = Menus(bot)
    interaction = interaction_for(bot)
    target = object()

    await bot.add_cog(cog)
    menu = bot.tree.get_command("Inspect build", type=discord.AppCommandType.message)
    assert isinstance(menu, app_commands.ContextMenu)
    assert menu.default_permissions == discord.Permissions(manage_messages=True)
    assert menu._locale_name is not None
    assert menu._locale_name.extras["fluent_message"] == tr(t"test-inspect-build = Inspect build")
    await menu._invoke(interaction.source, target)

    assert cog.target is target
    assert interaction.response.defer.await_args.kwargs == {"ephemeral": False, "thinking": True}
    await bot.remove_cog(cog.qualified_name)
    assert cog.ui.closed
    assert bot.tree.get_command("Inspect build", type=discord.AppCommandType.message) is None


async def test_failed_load_rolls_back_menu_and_scope() -> None:
    class Broken(Menus):
        @override
        async def cog_load(self) -> None:
            raise RuntimeError("broken")

    bot = installed_bot()
    cog = Broken(bot)

    with pytest.raises(RuntimeError, match="broken"):
        await bot.add_cog(cog)

    assert cog.ui.closed
    assert bot.tree.get_command("Inspect build", type=discord.AppCommandType.message) is None


async def test_option_declarations_preserve_native_translated_payloads() -> None:
    class Translator(app_commands.Translator):
        @override
        async def translate(
            self,
            string: app_commands.locale_str,
            locale: discord.Locale,
            context: app_commands.TranslationContext,
        ) -> str | None:
            if locale is discord.Locale.german and "fluent_message" in string.extras:
                return f"de_{string.message}"
            return None

    async def complete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return [app_commands.Choice(name=current, value=current)]

    name = tr(t"test-options-command = lookup")
    description = tr(t"test-options-help = Look up a build")
    option_name = tr(t"test-options-name = category")
    option_help = tr(t"test-options-description = Choose a category")
    choice_name = tr(t"test-options-choice = Door")

    @sd.command(name=to_locale_str(name), description=to_locale_str(description))
    @app_commands.rename(kind=to_locale_str(option_name))
    @app_commands.describe(kind=to_locale_str(option_help), query="Search text")
    @app_commands.choices(kind=[app_commands.Choice(name=to_locale_str(choice_name), value="door")])
    @app_commands.autocomplete(query=complete)
    async def legacy(request: Request, kind: str = "door", query: str | None = None) -> None:
        pass

    @sd.command(
        name=name,
        description=description,
        options={
            "kind": Option(name=option_name, description=option_help, choices=[Choice("door", choice_name)]),
            "query": Option(description="Search text", autocomplete=complete),
        },
    )
    async def declared(request: Request, kind: str = "door", query: str | None = None) -> None:
        pass

    bot = installed_bot()
    payload = await declared.get_translated_payload(bot.tree, Translator())
    assert payload == await legacy.get_translated_payload(bot.tree, Translator())
    assert payload["options"][0]["description_localizations"]["de"] == "de_Choose a category"
    assert payload["options"][0]["choices"][0]["name_localizations"]["de"] == "de_Door"
    assert declared._params["query"].autocomplete is complete
