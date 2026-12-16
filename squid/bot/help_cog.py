"""Render command discovery, focused command help, and project links."""

from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Protocol, Self, cast, override

import discord
from discord import app_commands
from discord.ext import commands
from discord.ext.commands import Cog as DiscordCog
from discord.ext.commands import Command, Group

import squid_ui as ui
import squid_ui.ext.discord as sd
import squid_ui_widgets as widgets
from squid.bot.actors import user_install_only
from squid.bot.ui import tr
from squid.bot.utils.autocomplete import AUTOCOMPLETE_CHOICE_LIMIT
from squid.core.suggestions.application import Candidate, rank
from squid_i18n import Text, inline_code, md, md_tr
from squid_ui.content.text import TextLike
from squid_ui.ext.discord import Cog, Option, Request, ResponseSpec, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    import squid.bot.app

DIRECTORY_CATEGORIES: tuple[tuple[Any, frozenset[str]], ...] = (
    (tr(t"help-build = Build"), frozenset({"build"})),
    (
        tr(t"help-discover = Discover"),
        frozenset({"creator", "daily", "random", "records", "search", "specialists", "tags"}),
    ),
    (tr(t"help-account = Account"), frozenset({"account", "notifications", "settings"})),
    (tr(t"help-community = Community"), frozenset({"poll", "recount"})),
    (
        tr(t"help-administration-setup = Administration & setup"),
        frozenset(
            {
                "access",
                "connection",
                "errors",
                "merge",
                "review",
                "redstoner",
                "runtime-settings",
                "server-settings",
                "starboard",
                "versions",
            }
        ),
    ),
    (tr(t"help-information = Information"), frozenset({"help"})),
)
"""Top-level command categories, kept separate so tests can check registered command names."""


type AnyCommand = Command[Any, ..., Any] | app_commands.Command[Any, ..., Any] | app_commands.Group

SUBMISSION_FORM_URL = "https://forms.gle/i9Nf6apGgPGTUohr9"
REGULATIONS_URL = "https://docs.google.com/document/d/1kDNXIvQ8uAMU5qRFXIk6nLxbVliIjcMu1MjHjLJrRH4/edit"
PROJECT_URL = "https://github.com/redstone-squid/Redstone-Squid"


def _public_commands(commands_: Iterable[AnyCommand]) -> list[AnyCommand]:
    """Hide internal commands and their descendants without running authorization checks.

    Prefix commands use `hidden`; app-only commands can set `extras={"help_hidden": True}`.
    Supply prefix entries first so hybrid commands retain their prefix visibility metadata.
    Normal commands stay discoverable even when the reader cannot currently run them.
    """
    by_name: dict[str, AnyCommand] = {}
    for command in commands_:
        by_name.setdefault(command.qualified_name, command)

    visible: list[AnyCommand] = []
    for command in by_name.values():
        ancestor: AnyCommand | None = command
        while ancestor is not None:
            ancestor = by_name.get(ancestor.qualified_name, ancestor)
            if getattr(ancestor, "hidden", False) or ancestor.extras.get("help_hidden", False):
                break
            # discord.py annotates prefix parents as GroupMixin, but these are command groups.
            ancestor = cast(AnyCommand | None, ancestor.parent)
        else:
            visible.append(command)
    return visible


class HelpClient(Protocol):
    """Bot facts rendered by the help screen."""

    @property
    def source_code_url(self) -> str | None: ...

    @property
    def user(self) -> discord.ClientUser | None: ...

    @property
    def tree(self) -> sd.CommandTree[Any]: ...


class HelpScreen(Screen):
    """A command browser that ends when replaced or timed out."""

    policy = ResponseSpec(timeout=300, audience="public", session=SessionSpec("help"))

    _path: tuple[str, ...] = ui.state(())

    def __init__(
        self, bot: HelpClient, commands_: Sequence[AnyCommand], command: str | None, *, guild_id: int | None = None
    ) -> None:
        self._bot = bot
        self._guild_id = guild_id
        self._commands = tuple(_public_commands(commands_))
        self._path = (command,) if command is not None else ()
        self._browser = widgets.Browser(
            ui.sources.ListSource(item for item in self._commands if item.parent is None),
            key="commands",
            identity=lambda item: item.qualified_name,
            label=lambda item: f"/{item.qualified_name}",
            summary=lambda item: md(t"{self._name(item)} — {_description(item)}"),
            detail=self._detail,
            pagination=ui.pages.auto(size=10),
            title=tr(t"help-redstone-squid-help = Redstone Squid help"),
            empty=tr(t"help-no-commands-are-available = No commands are available."),
        )

    def _find(self, needle: str | None) -> AnyCommand | None:
        if needle is None:
            return None
        folded = needle.casefold().removeprefix("/")
        return next((item for item in self._commands if item.qualified_name.casefold() == folded), None)

    def _name(self, command: AnyCommand) -> Text:
        """Mention a slash command so the reader can run it, or show other commands' names as code."""
        app_command = getattr(command, "app_command", command)
        if isinstance(app_command, app_commands.Command):
            return self._bot.tree.mention(app_command, guild_id=self._guild_id)
        return inline_code(f"/{command.qualified_name}")

    def _detail(self, command: AnyCommand) -> ui.LayoutNode[ComponentsV2Target, Request]:
        signature = getattr(command, "signature", "")
        qualified_name = command.qualified_name
        heading = md(t"{self._name(command)} {signature}") if signature else self._name(command)
        description = _description(command, detailed=True)
        children = tuple(
            item
            for item in self._commands
            if isinstance(item.parent, Command | app_commands.Group)
            and item.parent.qualified_name == command.qualified_name
        )
        return ui.section(
            ui.paginated(
                ui.paragraph(description, key="description"),
                bool(children)
                and ui.choices(
                    *(ui.choice(f"/{child.qualified_name}", key=child.qualified_name) for child in children),
                    key="subcommands",
                    placeholder=tr(t"help-choose-subcommand = Choose a subcommand"),
                    on_change=self._open_child_help,
                ).windowed(),
                key=f"help:{qualified_name}",
                title=heading,
            ),
            title=ui.heading(heading),
        )

    async def _open_child_help(self, event: ui.ChoiceEvent) -> None:
        if event.selected:
            self._path = (*self._path, event.selected[0])

    async def _back(self, _event: ui.PressEvent) -> None:
        self._path = self._path[:-1]

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        needle = self._path[-1] if self._path else None
        focused = self._find(needle)
        if needle is not None and focused is None:
            body: ui.LayoutNode[ComponentsV2Target, Request] = ui.section(
                ui.paragraph(md_tr(t"help-command-unavailable = No command named `{needle}` is available.")),
                title=ui.heading(tr(t"help-command-not-found = Command not found")),
            )
        elif focused is not None:
            body = self._detail(focused)
        else:
            body = self._browser
        project_url = self._bot.source_code_url or PROJECT_URL
        links: list[ui.semantic.Link] = [
            ui.link(tr(t"help-source = Source"), project_url, key="source"),
            ui.link(tr(t"help-submission-form = Submission form"), SUBMISSION_FORM_URL, key="form"),
            ui.link(
                tr(t"help-documentation = Documentation"),
                f"{project_url}/blob/master/docs/public/index.md",
                key="docs",
            ),
            ui.link(tr(t"help-regulations = Regulations"), REGULATIONS_URL, key="regulations"),
        ]
        if self._bot.user is not None:
            links.insert(
                0,
                ui.link(
                    tr(t"help-invite = Invite"),
                    f"https://discord.com/oauth2/authorize?client_id={self._bot.user.id}",
                    key="invite",
                ),
            )
        return (
            body,
            *((ui.action_row(ui.action(tr(t"bot-ui-back = Back"), self._back, key="back")),) if self._path else ()),
            ui.actions(*links, key="help-links", overflow="menu"),
        )


def _description(command: AnyCommand, *, detailed: bool = False) -> TextLike:
    """Use the declared app description when available, or prefix command help."""
    app_command = getattr(command, "app_command", command)
    if isinstance(app_command, app_commands.Command | app_commands.Group) and (
        label := app_command._locale_description
    ):
        message = label.extras.get("fluent_message")
        if isinstance(message, Text):
            return message
    prefix_help = getattr(command, "help" if detailed else "short_doc", None)
    return prefix_help or getattr(command, "description", "") or tr(t"help-no-details-provided = No details provided")


class HelpCog[BotT: squid.bot.app.RedstoneSquid](Cog[BotT]):
    """Show help for a command or a group of commands."""

    def __init__(self, bot: BotT):
        super().__init__(bot)
        help_command = Help()
        help_command.cog = self
        self.bot.help_command = help_command

    # /help [command]
    @discord.app_commands.allowed_installs(guilds=True, users=True)
    @discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        description=tr(t"command-help-help = Show a grouped command directory or focused command details."),
        name=tr(t"command-help-name = help"),
        options={
            "command": Option(
                name=tr(t"command-help-command-name = command"),
                description=tr(t"help-the-command-to-get-help-for = The command to get help for."),
            )
        },
    )
    async def help(self, request: Request[Self, BotT], command: str | None) -> HelpScreen:
        """Show a grouped command directory or focused command details."""
        if user_install_only(request.interaction):
            await request.defer("private")
        guild_id = None if request.guild is None else request.guild.id
        return HelpScreen(self.bot, self._all_commands(request.interaction), command, guild_id=guild_id)

    def _all_commands(self, interaction: discord.Interaction[BotT] | None = None) -> list[AnyCommand]:
        """Combine loaded prefix and app commands, preferring prefix entries for duplicate names.

        This collection does not filter hidden commands or evaluate caller permissions.
        """
        personal = user_install_only(interaction)
        commands_: list[AnyCommand] = [] if personal else list(self.bot.walk_commands())
        known = {item.qualified_name for item in commands_}
        for root in self.bot.tree.get_commands(type=discord.AppCommandType.chat_input):
            if personal and not (root.allowed_installs and root.allowed_installs.user):
                continue
            if interaction is not None and interaction.guild_id is None and root.guild_only:
                continue
            app_commands_ = (root, *root.walk_commands()) if isinstance(root, app_commands.Group) else (root,)
            for item in app_commands_:
                if item.qualified_name not in known:
                    commands_.append(item)
                    known.add(item.qualified_name)
        return commands_

    @help.autocomplete("command")
    async def command_autocomplete(
        self, interaction: discord.Interaction[BotT], needle: str
    ) -> list[app_commands.Choice[str]]:
        """Complete public command names without evaluating caller permissions.

        Not a registry source: the candidates are this process's loaded command tree, which no
        other surface can see. It still ranks through the shared matcher so `/help` orders results
        the same way every other autocomplete does.
        """
        public = _public_commands(self._all_commands(interaction))
        if not needle:
            return [
                app_commands.Choice(name=command.qualified_name, value=command.qualified_name)
                for command in public
                if command.parent is None
            ][:AUTOCOMPLETE_CHOICE_LIMIT]

        candidates = [Candidate.create(command.qualified_name) for command in public]
        return [
            app_commands.Choice(name=match.label, value=match.value)
            for match in rank(needle, candidates, limit=AUTOCOMPLETE_CHOICE_LIMIT)
        ]


class Help(commands.HelpCommand):
    """Adapt prefix and internal help requests to the shared command browser."""

    def __init__(self) -> None:
        super().__init__(command_attrs={"help": "Show help for a command or a group of commands."})

    async def _show(self, command: str | None = None, *, commands_: Sequence[AnyCommand] | None = None) -> None:
        cog = self.cog
        assert isinstance(cog, HelpCog)
        # Internal send_help calls retain the invoking command's UI scope.
        request = await sd.request(cast(commands.Context[commands.Bot], self.context))
        await request.respond(HelpScreen(cog.bot, cog._all_commands() if commands_ is None else commands_, command))

    @override
    async def command_callback(self, ctx: commands.Context, /, *, command: str | None = None) -> None:
        await self.prepare_help_command(ctx, command)
        if command is not None:
            cog = ctx.bot.get_cog(command)
            if cog is not None:
                await self.send_cog_help(cog)
                return
            # Resolve prefix aliases before looking up the shared prefix and slash directory.
            resolved = ctx.bot.get_command(command)
            if resolved is not None:
                command = resolved.qualified_name
        await self._show(command)

    @override
    async def send_bot_help(self, mapping: Mapping[DiscordCog | None, list[Command[Any, ..., Any]]], /) -> None:
        await self._show()

    @override
    async def send_command_help(self, command: Command[Any, ..., Any], /) -> None:
        await self._show(command.qualified_name)

    @override
    async def send_group_help(self, group: Group[Any, ..., Any], /) -> None:
        await self._show(group.qualified_name)

    @override
    async def send_cog_help(self, cog: DiscordCog, /) -> None:
        await self._show(commands_=[*cog.walk_commands(), *cog.walk_app_commands()])


async def setup(bot: squid.bot.app.RedstoneSquid):
    """Called by discord.py when the cog is added to the bot via bot.load_extension."""
    await bot.add_cog(HelpCog(bot))
