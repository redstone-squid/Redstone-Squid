"""Command decorators that inject a request and return discord.py's own objects."""

from typing import Any, Self, cast, override

import discord
import pytest
from discord import app_commands
from discord.ext import commands

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid_i18n import tr
from squid_ui import paragraph
from squid_ui.ext.discord.commands import to_locale_str
from squid_ui.ext.discord.delivery import DeliveryResult
from squid_ui.ext.discord.testing import ContextHarness, InteractionHarness, payload_texts
from squid_ui.interactions.forms import FormSpec, TextField


def installed_bot(config: sd.Config | None = None) -> commands.Bot:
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


class Builds(sd.Cog[commands.Bot]):
    def __init__(self, bot: commands.Bot) -> None:
        super().__init__(bot)
        self.request: sd.Request[Self] | None = None

    @sd.command(defer="private")
    async def build(self, request: sd.Request[Self], build_id: int) -> str:
        self.request = request
        return f"Build {build_id}"

    @sd.hybrid_command()
    async def prefix(self, request: sd.Request[Self]) -> str:
        self.request = request
        return "Prefix"

    @sd.prefix_command(name="text-only", aliases=["t"], hidden=True)
    async def text_only(self, request: sd.Request[Self]) -> str:
        self.request = request
        return "Text only"

    @sd.autocomplete()
    async def choices(self, request: sd.Request[Self], current: str) -> list[tuple[str, str]]:
        assert request.owner is self
        return [(f"{current} {index}", str(index)) for index in range(30)]


async def test_command_is_a_native_command_that_injects_the_cog_request() -> None:
    bot = installed_bot()
    cog = Builds(bot)
    interaction = interaction_for(bot)

    assert isinstance(cog.build, app_commands.Command)
    assert cog.build.binding is cog
    await run(cog.build, cog, interaction.source, 42)

    assert cog.request is not None
    assert cog.request.owner is cog
    assert cog.request.scope is cog.ui
    assert cog.request.source is interaction.source
    assert interaction.response.defer.await_args.kwargs == {"ephemeral": True, "thinking": True}
    interaction.edit_original_response.assert_awaited_once()


async def test_command_signature_shows_discord_the_native_source() -> None:
    parameters = Builds.build._params
    assert list(parameters) == ["build_id"]
    assert parameters["build_id"].type is discord.AppCommandOptionType.integer


@pytest.mark.parametrize("decorate", [sd.prefix_command(), sd.hybrid_command(), sd.hybrid_group()])
def test_text_command_parameters_support_help_and_conversion(decorate: Any) -> None:
    async def lookup(request: sd.Request[Any], build_id: int, limit: int = 10) -> None:
        pass

    command = decorate(lookup)

    assert command.signature == "<build_id> [limit=10]"
    assert list(command.params) == ["build_id", "limit"]
    assert command.params["build_id"].converter is int
    assert command.params["build_id"].required
    assert not command.params["limit"].required


def test_prefix_command_preserves_parameter_display_metadata() -> None:
    @sd.prefix_command()
    async def lookup(
        request: sd.Request[Any],
        build_id: int = commands.parameter(default=42, displayed_name="build", description="Build ID"),
    ) -> None:
        pass

    assert lookup.signature == "[build=42]"
    assert lookup.params["build_id"].description == "Build ID"


async def test_the_request_is_memoized_on_the_interaction() -> None:
    bot = installed_bot()
    cog = Builds(bot)
    interaction = interaction_for(bot)

    await run(cog.build, cog, interaction.source, 1)

    assert await sd.request(interaction.source) is cog.request
    assert interaction.extras["squid_ui.ext.discord.request"] is cog.request


async def test_hybrid_command_answers_a_prefix_context() -> None:
    bot = installed_bot()
    cog = Builds(bot)
    context = ContextHarness(bot=bot)

    assert isinstance(cog.prefix, commands.HybridCommand)
    await run(cog.prefix, cog, context.source)

    assert cog.request is not None
    assert cog.request.owner is cog
    context.send.assert_awaited_once()


async def test_prefix_command_stays_off_the_app_command_tree() -> None:
    bot = installed_bot()
    cog = Builds(bot)
    context = ContextHarness(bot=bot)

    assert type(cog.text_only) is commands.Command
    assert cog.text_only.name == "text-only"
    assert cog.text_only.aliases == ["t"]
    assert cog.text_only.hidden
    assert [c.name for c in cog.__cog_app_commands__] == ["build"]
    assert {c.name for c in cog.__cog_commands__} == {"prefix", "text-only"}
    await run(cog.text_only, cog, context.source)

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


class Forms(sd.Cog[commands.Bot]):
    @sd.command()
    async def open(self, request: sd.Request[Self]) -> FormSpec:
        return FormSpec("Edit", (TextField(key="name", label="Name"),))


async def test_a_returned_form_opens_as_the_initial_response() -> None:
    bot = installed_bot()
    cog = Forms(bot)
    interaction = interaction_for(bot)

    await run(cog.open, cog, interaction.source)

    assert len(interaction.modals) == 1
    assert not interaction.sends


class Grouped(sd.Cog[commands.Bot]):
    admin = sd.Group(name="admin", description="Administration", defer="public")

    def __init__(self, bot: commands.Bot) -> None:
        super().__init__(bot)
        self.request: sd.Request[Self] | None = None

    @admin.command(name="inherits")
    async def inherits(self, request: sd.Request[Self]) -> str:
        self.request = request
        return "Inherited"

    @admin.command(name="overrides", defer="private")
    async def overrides(self, request: sd.Request[Self]) -> str:
        self.request = request
        return "Overridden"


async def test_instance_group_members_inherit_defer_and_bind_to_the_cog() -> None:
    bot = installed_bot()
    cog = Grouped(bot)
    interaction = interaction_for(bot)
    interaction.command = cog.inherits

    assert cog.inherits.parent is cog.admin
    assert cog.inherits.binding is cog
    await run(cog.inherits, cog, interaction.source)

    assert interaction.response.defer.await_args.kwargs == {"ephemeral": False, "thinking": True}
    assert cog.request is not None and cog.request.scope is cog.ui


async def test_a_member_policy_overrides_its_group() -> None:
    bot = installed_bot()
    cog = Grouped(bot)
    interaction = interaction_for(bot)
    interaction.command = cog.overrides

    await run(cog.overrides, cog, interaction.source)

    assert interaction.response.defer.await_args.kwargs == {"ephemeral": True, "thinking": True}


class Tools(sd.Group, name="tools", description="Tools"):
    defer = "private"

    @sd.command(name="ping")
    async def ping(self, request: sd.Request[Self]) -> str:
        return "Pong"


async def test_class_body_group_members_inherit_the_class_policy() -> None:
    bot = installed_bot()
    tools = Tools()
    interaction = interaction_for(bot)
    interaction.command = tools.ping

    assert tools.ping.binding is tools
    await run(tools.ping, tools, interaction.source)

    assert interaction.response.defer.await_args.kwargs == {"ephemeral": True, "thinking": True}
    assert (await sd.request(interaction.source)).scope is cast(Any, bot).ui.app


async def test_defer_then_resolving_the_request_again_shares_the_ledger() -> None:
    """Re-resolving a deferred interaction must preserve its acknowledgement ledger."""
    bot = installed_bot()
    cog = Builds(bot)
    interaction = interaction_for(bot)

    await run(cog.build, cog, interaction.source, 1)
    again = await sd.request(interaction.source)

    assert again.deferred == "private"
    assert again.responded


async def test_a_foreign_defer_is_rejected() -> None:
    bot = installed_bot()
    interaction = interaction_for(bot)
    await interaction.response.defer(thinking=True)

    with pytest.raises(RuntimeError, match="outside this request ledger"):
        await (await sd.request(interaction.source)).respond("late")


def render_failure(request: sd.Request[Any], error: Exception) -> sl.LayoutNode:
    return paragraph(f"failed: {error}")


class Slow(sd.Cog[commands.Bot]):
    @sd.command(pending="Working…")
    async def work(self, request: sd.Request[Self], outcome: str) -> sl.LayoutNode | None:
        if outcome == "fail":
            raise ValueError("boom")
        if outcome == "none":
            return None
        return paragraph("Done")


@pytest.mark.parametrize("outcome", ["ok", "none"])
async def test_pending_shows_a_card_then_the_result(outcome: str) -> None:
    bot = installed_bot()
    cog = Slow(bot)
    interaction = interaction_for(bot)

    await run(cog.work, cog, interaction.source, outcome)

    [sent] = interaction.sends
    assert "Working…" in payload_texts(sent.kwargs["view"])
    if outcome == "none":
        assert not interaction.edits
    else:
        assert "Done" in payload_texts(interaction.edits[-1].kwargs["view"])


async def test_pending_failure_uses_the_error_policy_and_reraises() -> None:
    observed: list[tuple[Exception, DeliveryResult | None]] = []

    async def observe(request: sd.Request[Any], error: Exception, delivery: DeliveryResult | None) -> None:
        observed.append((error, delivery))

    bot = installed_bot(sd.Config(errors=sd.ErrorPolicy(render=render_failure, observe=observe)))
    cog = Slow(bot)
    interaction = interaction_for(bot)

    with pytest.raises(ValueError, match="boom"):
        await run(cog.work, cog, interaction.source, "fail")

    assert "failed: boom" in payload_texts(interaction.edits[-1].kwargs["view"])
    [(error, delivery)] = observed
    assert isinstance(error, ValueError)
    assert delivery is not None


class Menus(sd.Cog[commands.Bot]):
    def __init__(self, bot: commands.Bot) -> None:
        super().__init__(bot)
        self.target: object | None = None

    @sd.context_menu(
        name=to_locale_str(tr(t"test-inspect-build = Inspect build")),
        defer="public",
        default_permissions=discord.Permissions(manage_messages=True),
    )
    async def inspect(self, request: sd.Request[Self], target: discord.Message) -> str:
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


@pytest.mark.parametrize("call_super", [False, True])
async def test_native_lifecycle_hooks_keep_scope_cleanup(call_super: bool) -> None:
    events: list[str] = []

    class Parent(Menus):
        @override
        async def cog_load(self) -> None:
            events.append("parent load")
            await super().cog_load()

        @override
        async def cog_unload(self) -> None:
            events.append("parent unload")
            await super().cog_unload()

    class Child(Parent):
        @override
        async def cog_load(self) -> None:
            assert self.bot.tree.get_command("Inspect build", type=discord.AppCommandType.message) is not None
            assert not self.ui.closed
            events.append("child load")
            if call_super:
                await super().cog_load()

        @override
        async def cog_unload(self) -> None:
            assert self.bot.tree.get_command("Inspect build", type=discord.AppCommandType.message) is not None
            assert not self.ui.closed
            events.append("child unload")
            if call_super:
                await super().cog_unload()

    bot = installed_bot()
    cog = Child(bot)
    await bot.add_cog(cog)
    await bot.remove_cog(cog.qualified_name)

    expected = (
        ["child load", "parent load", "child unload", "parent unload"] if call_super else ["child load", "child unload"]
    )
    assert events == expected
    assert cog.ui.closed
    assert bot.tree.get_command("Inspect build", type=discord.AppCommandType.message) is None


async def test_failed_native_unload_still_closes_scope() -> None:
    class Broken(Menus):
        @override
        async def cog_unload(self) -> None:
            raise RuntimeError("broken")

    bot = installed_bot()
    cog = Broken(bot)
    await bot.add_cog(cog)
    with pytest.raises(RuntimeError, match="broken"):
        await cog.cog_unload()

    assert cog.ui.closed
    assert bot.tree.get_command("Inspect build", type=discord.AppCommandType.message) is None
    await bot.remove_cog(cog.qualified_name)


async def test_inherited_lifecycle_hooks_are_bound_to_each_instance() -> None:
    loaded: list[commands.Cog] = []

    class Parent(Menus):
        @override
        async def cog_load(self) -> None:
            loaded.append(self)

    class Child(Parent):
        pass

    first = Child(installed_bot())
    second = Child(installed_bot())
    await first.bot.add_cog(first)
    await second.bot.add_cog(second)
    assert loaded == [first, second]
    await first.bot.remove_cog(first.qualified_name)
    assert not second.ui.closed
    await second.bot.remove_cog(second.qualified_name)


def test_request_must_occupy_the_native_source_slot() -> None:
    with pytest.raises(TypeError, match="native source slot"):

        @cast(Any, sd.command())
        async def misplaced(owner: object, value: int, request: sd.Request[object]) -> None:
            pass


async def test_cog_finds_the_installed_runtime_without_a_bot_ui_attribute() -> None:
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
    runtime = sd.install(bot)
    cog = sd.Cog(bot)

    assert cog.ui is runtime.scope(cog)
    await cog.cog_unload()
    assert cog.ui.closed
    await bot.close()


class NativeCommands(sd.Cog[commands.Bot]):
    @app_commands.command(name="native-slash")
    async def slash(self, interaction: discord.Interaction) -> None:
        await (await sd.request(interaction)).respond(sl.paragraph("Slash"))

    @commands.command(name="native-prefix")
    async def prefix(self, context: commands.Context) -> None:
        await (await sd.request(context)).respond(sl.paragraph("Prefix"))


@pytest.mark.parametrize("source", ["slash", "prefix"])
async def test_native_commands_infer_the_cog_scope(source: str) -> None:
    bot = installed_bot()
    cog = NativeCommands(bot)
    await bot.add_cog(cog)
    if source == "slash":
        harness = interaction_for(bot)
        harness.command = cog.slash
        native = harness.source
        command = cog.slash
    else:
        context = ContextHarness(bot=bot)
        context.command = cog.prefix
        native = context.source
        command = cog.prefix

    await run(command, cog, native)

    request = await sd.request(native)
    assert request.scope is cog.ui
    assert request.owner is cog
    await bot.close()


async def test_inference_claims_a_request_resolved_before_command_lookup() -> None:
    bot = installed_bot()
    cog = NativeCommands(bot)
    harness = interaction_for(bot)
    early = await sd.request(harness.source)
    harness.command = cog.slash

    resolved = await sd.request(harness.source)

    assert resolved is early
    assert resolved.scope is cog.ui


async def test_native_command_cannot_be_resolved_through_another_cog() -> None:
    bot = installed_bot()
    cog = NativeCommands(bot)
    other = Builds(bot)
    harness = interaction_for(bot)
    harness.command = cog.slash

    with pytest.raises(ValueError, match="different UI scope"):
        await other.ui.request(harness.source)


async def test_missing_native_command_owner_is_not_an_application_request() -> None:
    class Unregistered(commands.Cog):
        @app_commands.command()
        async def native(self, interaction: discord.Interaction) -> None:
            pass

    bot = installed_bot()
    cog = Unregistered()
    harness = interaction_for(bot)
    harness.command = cog.native

    with pytest.raises(RuntimeError, match="no live UI scope"):
        await sd.request(harness.source)
    assert "squid_ui.ext.discord.request" not in harness.extras


async def test_unloaded_cog_dispatch_does_not_open_application_owned_panels() -> None:
    bot = installed_bot()
    cog = Builds(bot)
    harness = interaction_for(bot)
    await cog.cog_unload()

    with pytest.raises(RuntimeError, match="no live UI scope"):
        await run(cog.build, cog, harness.source, 42)
    assert not harness.deferrals
    assert not harness.sends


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
    async def legacy(request: sd.Request, kind: str = "door", query: str | None = None) -> None:
        pass

    @sd.command(
        name=name,
        description=description,
        options={
            "kind": sd.Option(name=option_name, description=option_help, choices=[sd.Choice("door", choice_name)]),
            "query": sd.Option(description="Search text", autocomplete=complete),
        },
    )
    async def declared(request: sd.Request, kind: str = "door", query: str | None = None) -> None:
        pass

    bot = installed_bot()
    payload = await declared.get_translated_payload(bot.tree, Translator())
    assert payload == await legacy.get_translated_payload(bot.tree, Translator())
    assert payload["options"][0]["description_localizations"]["de"] == "de_Choose a category"
    assert payload["options"][0]["choices"][0]["name_localizations"]["de"] == "de_Door"
    assert declared._params["query"].autocomplete is complete


def test_group_options_preserve_other_native_metadata() -> None:
    group = sd.Group(name="build", description="Build commands")

    @group.command(options={"build_id": sd.Option(name="build", description="Build ID")})
    @app_commands.describe(count="Number of builds")
    @app_commands.choices(count=[app_commands.Choice(name="One", value=1)])
    async def show(request: sd.Request, build_id: int, count: int = 1) -> None:
        pass

    assert group.get_command("show") is show
    assert show.parameters[0].display_name == "build"
    assert show.parameters[0].description == "Build ID"
    assert show.parameters[1].description == "Number of builds"
    assert show.parameters[1].choices[0].value == 1
    assert show.parameters[1].default == 1


@pytest.mark.parametrize("name", ["missing", "request"])
def test_options_reject_unknown_or_source_parameters(name: str) -> None:
    with pytest.raises(TypeError, match="Unknown command option"):

        @sd.command(options={name: sd.Option(description="Not an option")})
        async def show(request: sd.Request, build_id: int) -> None:
            pass


def test_options_reject_choices_with_autocomplete() -> None:
    async def complete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return []

    with pytest.raises(TypeError, match="both choices and autocomplete"):

        @sd.command(options={"kind": sd.Option(autocomplete=complete)})
        @app_commands.choices(kind=[app_commands.Choice(name="Door", value="door")])
        async def show(request: sd.Request, kind: str) -> None:
            pass
