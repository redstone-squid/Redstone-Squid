"""Various admin commands for the bot."""

import io
import json
import logging
import re
from functools import partial
from typing import TYPE_CHECKING, Literal, Self

import discord
from discord import app_commands
from discord.ext import commands
from discord.ext.commands import Greedy
from pydantic import ValidationError

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.actors import installation_audience
from squid.bot.cases_cog import CaseCog
from squid.bot.reactions import ReactionEvent, ReactionFilter, reaction_handler
from squid.bot.tags_view import TagsScreen
from squid.bot.ui import render_payload, text_node
from squid.bot.utils.autocomplete import suggests
from squid.bot.utils.permissions import Grants, enforce, requires
from squid.core.accounts.domain import IdentityProvider
from squid.core.edits.domain import EditCommand, EditValues, LatestRevision, Revision
from squid.core.i18n import tr
from squid.core.permissions.domain.catalogue import (
    MESSAGE_ARCHIVE_CREATE,
    RESTRICTION_ALIAS_CREATE,
    SETTINGS_RUNTIME_EDIT,
    SETTINGS_RUNTIME_VIEW,
    TAG_PROPOSAL_APPROVE,
    TAG_PROPOSAL_ARCHIVE,
    TAG_PROPOSAL_LIST,
    TAG_PROPOSAL_REJECT,
)
from squid.core.settings.application.edits import RUNTIME_EDIT, RUNTIME_TARGET
from squid_i18n import Text, TextLike, md_tr
from squid_ui.ext.discord import Cog, CommandResult, Option, Request
from squid_ui.ext.discord.commands import to_locale_str
from squid_ui.ext.discord.limits import CLASSIC_LIMITS
from squid_ui.ext.discord.locks import KeyedLock

if TYPE_CHECKING:
    import squid.bot.app

logger = logging.getLogger(__name__)


class Admin[BotT: squid.bot.app.RedstoneSquid](Cog[BotT]):
    """Cog for admin commands."""

    def __init__(self, bot: BotT):
        super().__init__(bot)
        self._pending_archives: dict[tuple[int, int], discord.Message] = {}
        self._paste_locks: KeyedLock[int] = KeyedLock()
        self._archive_header_pattern = re.compile(r"^<@!?(\d+)>.*wrote:")

    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @sd.command(
        name=tr(t"command-tags-name = tags"),
        description=tr(t"command-tags-help = Browse, propose, and moderate build tags"),
        defer=installation_audience,
    )
    async def tags_workspace(self, request: Request[Self, BotT]) -> TagsScreen:
        """Open the tag library, with the moderation and alias tabs the user's grants allow."""
        nodes = (
            TAG_PROPOSAL_LIST,
            TAG_PROPOSAL_APPROVE,
            TAG_PROPOSAL_REJECT,
            TAG_PROPOSAL_ARCHIVE,
            RESTRICTION_ALIAS_CREATE,
        )

        grants = await Grants.load(request, *nodes)
        account = await self.bot.current_application().accounts.get_account_by_identity(
            IdentityProvider.DISCORD,
            str(request.user.id),
        )
        account_id = (
            # ORM identity columns may still be None before flush.
            account.id
            if (
                account is not None and account.id is not None  # pyright: ignore[reportUnnecessaryComparison]
            )
            else None
        )
        return TagsScreen(
            self.bot,
            partial(request.client.actors.resolve, request, refresh=True),
            actor_account_id=account_id,
            grants=grants,
        )

    @sd.context_menu(
        name=to_locale_str(tr(t"command-archive-message-name = Archive Message")),
        defer="private",
        default_permissions=discord.Permissions(manage_messages=True),
    )
    async def archive_message_context(self, request: Request[Self, BotT], message: discord.Message) -> CommandResult:
        """Select a message to move with /paste in another channel."""
        await enforce(request, MESSAGE_ARCHIVE_CREATE)
        if request.guild is None or message.guild != request.guild:
            return text_node(tr(t"admin-that-message-is-not-from-this-server = That message is not from this server."))
        self._pending_archives[request.guild.id, request.user.id] = message
        paste = request.mention(self.paste)
        return text_node(
            tr(t"admin-message-queued = Message selected. Run {paste} in the destination channel to move it.")
        )

    @sd.command(
        name=to_locale_str(tr(t"command-paste-name = paste")),
        description=to_locale_str(tr(t"command-paste-help = Move your selected archive message into this channel")),
        defer="public",
    )
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.guild_only()
    async def paste(self, request: Request[Self, BotT]) -> CommandResult:
        """Move the caller's selected message within the same server.

        Selections last until used, replaced, or the bot restarts.
        """
        await enforce(request, MESSAGE_ARCHIVE_CREATE)
        if request.guild is None or request.channel is None:
            paste = request.mention(self.paste)
            return text_node(tr(t"admin-paste-in-server = Use {paste} in a server channel."))
        key = (request.guild.id, request.user.id)
        message = self._pending_archives.get(key)
        empty = tr(t"admin-paste-empty = Select a message with Apps → Archive Message first.")
        if message is None:
            return text_node(empty)
        # Two moderators can select the same message. Serialize its fetch through deletion.
        async with self._paste_locks.hold(message.id):
            if self._pending_archives.get(key) is not message:
                return text_node(empty)
            member = await request.guild.fetch_member(request.user.id)
            if not isinstance(message.channel, (discord.TextChannel, discord.Thread, discord.VoiceChannel)):
                return text_node(tr(t"admin-paste-source-unavailable = The source channel is unavailable."))
            permissions = message.channel.permissions_for(member)
            if not permissions.view_channel or not permissions.read_message_history:
                return text_node(tr(t"admin-paste-source-hidden = You no longer have access to the source message."))
            if request.channel == message.channel:
                paste = request.mention(self.paste)
                return text_node(
                    tr(t"admin-paste-same-channel = Run {paste} in a different channel to move this message.")
                )
            try:
                current = await message.channel.fetch_message(message.id)
            except discord.NotFound:
                if self._pending_archives.get(key) is message:
                    del self._pending_archives[key]
                return text_node(tr(t"admin-paste-source-deleted = The selected message has been deleted."))
            assert request.interaction is not None
            sent_message = await self._copy_message(current, request.interaction)
            # Retire the selection before any further Discord calls can fail.
            if self._pending_archives.get(key) is message:
                del self._pending_archives[key]
            try:
                await sent_message.add_reaction("❌")
            except discord.HTTPException:
                logger.warning("Could not add the delete reaction to archived copy %s", sent_message.id, exc_info=True)
            try:
                await current.delete()
            except discord.NotFound:
                pass
            except discord.HTTPException:
                logger.warning("Could not delete archived message %s", current.id, exc_info=True)
                url = ui.text_link(current.jump_url, current.jump_url)
                remaining = md_tr(
                    t"admin-paste-original-remains = The message was copied, but I could not delete the original. Delete it yourself to finish the move: {url}"
                )
                await request.interaction.followup.send(
                    view=render_payload([text_node(remaining)]).layout, ephemeral=True
                )
        return None

    @staticmethod
    async def _copy_message(message: discord.Message, interaction: discord.Interaction) -> discord.InteractionMessage:
        """Publish the copy as the public command response."""
        author = message.author
        header = f"{author.mention} ({author.name} `<@{author.id}>`) wrote:"
        footer = ""
        if message.reactions:
            footer += "\n" + " ".join(f"{reaction.emoji}:{reaction.count}" for reaction in message.reactions)
        delete_hint = tr(
            t"admin-archive-delete-hint = If you are the author, you may delete this message by reacting with ❌."
        )
        footer += f"\n{delete_hint.resolve()}"
        # Interaction responses cannot carry native stickers; retain their CDN links.
        if message.stickers:
            footer += "\n" + "\n".join(sticker.url for sticker in message.stickers)
        text = message.clean_content
        content = f"{header}\n```\n{text}```{footer}"
        attachments = [await attachment.to_file() for attachment in message.attachments]
        # A long message leaves no room for what the copy adds, and a code fence would end the copy's own.
        if len(content) > CLASSIC_LIMITS.content or "```" in text:
            see_file = tr(t"admin-archive-see-file = See message.txt")
            content = f"{header} ({see_file.resolve()}){footer}"
            attachments.insert(0, discord.File(io.BytesIO(text.encode()), filename="message.txt"))
        return await interaction.edit_original_response(
            content=content,
            embeds=message.embeds,
            attachments=attachments,
            allowed_mentions=discord.AllowedMentions(everyone=False, users=(author,), roles=False, replied_user=False),
        )

    @reaction_handler("add", filter=ReactionFilter(emojis=frozenset({"❌"})), recover=True)
    async def delete_archived_message(self, event: ReactionEvent) -> None:
        """Delete an archived copy when the original message's author reacts with ❌."""
        payload = event.payload
        message = await event.message(own=True)
        if message is None:
            return
        header = message.content.splitlines()[0] if message.content else ""
        match = self._archive_header_pattern.match(header)
        if not match:
            return
        author_id = int(match.group(1))
        if author_id != payload.user_id:
            return
        await message.delete()

    @sd.command(
        name=tr(t"command-runtime-settings-name = runtime-settings"),
        description=tr(t"command-runtime-settings-help = View or change global runtime settings"),
        defer="private",
        options={
            "setting": Option(
                name=tr(t"command-runtime-settings-setting-name = setting"),
                description=tr(
                    t"command-runtime-settings-setting-help = Choose a setting by name. Omit to list settings and current values."
                ),
                autocomplete=suggests("runtime_setting_names"),
            ),
            "value": Option(
                name=tr(t"command-runtime-settings-value-name = value"),
                description=tr(
                    t"command-runtime-settings-value-help = New JSON value, such as true or 0.25. Omit to inspect the setting."
                ),
            ),
            "revision": Option(
                name=tr(t"command-runtime-settings-revision-name = revision"),
                description=tr(
                    t"command-runtime-settings-revision-help = Optional revision from the settings snapshot to prevent overwriting newer changes."
                ),
            ),
        },
    )
    async def runtime_settings_slash(
        self,
        request: Request[Self, BotT],
        setting: str | None = None,
        value: str | None = None,
        revision: int | None = None,
    ) -> CommandResult:
        return await self._runtime_settings(request, setting, value=value, revision=revision)

    @sd.prefix_command(name="runtime-settings")
    @requires(SETTINGS_RUNTIME_VIEW, SETTINGS_RUNTIME_EDIT, mode="any")
    async def runtime_settings(
        self,
        request: Request[Self, BotT],
        setting: str | None = None,
        *,
        value: str | None = None,
    ) -> CommandResult:
        """View or change global runtime settings with JSON values."""
        return await self._runtime_settings(request, setting, value=value)

    async def _runtime_settings(
        self,
        request: Request[Self, BotT],
        setting: str | None = None,
        *,
        value: str | None = None,
        revision: int | None = None,
    ) -> CommandResult:
        """Inspect settings or change one using a JSON value, e.g. welcome_forward_chance 0.25.

        Booleans use true/false; settings ending in _ids accept an array of IDs.
        Changes apply to subsequent operations. Vote defaults affect new sessions only.
        """
        await enforce(request, SETTINGS_RUNTIME_EDIT if value is not None else SETTINGS_RUNTIME_VIEW)
        service = self.bot.current_application().settings
        if value is not None and setting is None:
            return text_node(tr(t"runtime-settings-choose = Choose a setting to change."))
        if setting is None:
            settings, current_revision = await service.runtime_snapshot()
            return text_node(json.dumps(settings.model_dump(mode="json") | {"revision": current_revision}, indent=2))
        if value is None:
            settings, current_revision = await service.runtime_snapshot()
            if setting not in type(settings).model_fields:
                return text_node(
                    tr(
                        t"runtime-settings-unknown = Unknown runtime setting. Run runtime-settings to list available names."
                    )
                )
            if setting == "title_baseline":
                prefs = await service.baseline_preferences(shared=True)
                baseline = settings.title_baseline
                rows: list[TextLike] = [
                    tr(t"runtime-settings-current = Current value: {baseline!s} (revision {current_revision!s})"),
                    tr(t"runtime-settings-no-baseline = [] · No baseline"),
                ]
                rows.extend(f"{tag.id} · {tag.name}" for tag in prefs.options)
                return text_node(Text.join("\n", rows))
            schema = type(settings).model_json_schema()["properties"][setting]
            schema_json = json.dumps(schema, indent=2)
            current = json.dumps(settings.model_dump(mode="json")[setting])
            return text_node(
                tr(t"""
                    runtime-settings-schema = {setting}: {current} (revision {current_revision!s})
                        JSON value schema (default is an example):
                        {schema_json}
                    """)
            )
        account = await self.bot.current_application().accounts.get_account_by_identity(
            IdentityProvider.DISCORD,
            str(request.user.id),
        )
        if (
            account is None or account.id is None  # pyright: ignore[reportUnnecessaryComparison]
        ):
            account_command = request.mention("account")
            return text_node(
                tr(
                    t"runtime-settings-account-required = Create your account with {account_command} before changing runtime settings."
                )
            )
        if revision is not None and revision < 1:
            return text_node(tr(t"runtime-settings-revision-positive = Revision must be positive."))
        try:
            actor = await request.client.actors.resolve(request)
            result = await self.bot.application_for(actor).edits.execute(
                EditCommand(
                    RUNTIME_EDIT,
                    (LatestRevision(RUNTIME_TARGET) if revision is None else Revision(RUNTIME_TARGET, revision),),
                    EditValues.of({setting: json.loads(value)}),
                )
            )
        except (json.JSONDecodeError, ValidationError) as exc:
            return text_node(tr(t"runtime-settings-invalid = Invalid setting: {exc!s}"))
        self.bot.runtime_settings_cache.invalidate()
        assert result.receipt is not None
        saved = json.dumps(result.receipt.after.unpack()[setting])
        new_revision = result.outcome.revisions[0].value
        return text_node(tr(t"runtime-settings-saved = Saved {setting}: {saved} (revision {new_revision!s})"))

    @sd.prefix_command(name="case-staff")
    @requires(SETTINGS_RUNTIME_VIEW)
    async def case_staff(self, request: Request[Self, BotT]) -> CommandResult:
        """List staff who cannot see the case forum because they are not in the home server."""
        cog = self.bot.get_cog(CaseCog.__name__)
        outside = await cog.staff_outside() if isinstance(cog, CaseCog) else []
        if not outside:
            return text_node(tr(t"case-staff-all-in = Everyone who may discuss cases is in the home server."))
        names = "\n".join(
            f"{discord.utils.escape_markdown(user.name)} ({user.id})" if isinstance(user, discord.User) else str(user)
            for user in outside
        )
        return text_node(
            tr(t"""
                case-staff-outside = These staff are not in the home server, so they cannot see the case forum. Invite them, or they can use the website.
                    {names}
                """)
        )

    @sd.prefix_command(name="s", hidden=True)
    @commands.is_owner()
    async def sync(self, request: Request[Self, BotT], guilds: Greedy[discord.Object], spec: Literal["~", "*", "^"] | None = None) -> CommandResult:  # fmt: skip
        """Sync application commands; see docs/operator-commands.md for scope flags."""
        tree = self.bot.tree
        # discord.py reads a missing guild as the global tree, so "^" in a DM would clear every command.
        if not guilds and spec is not None and request.guild is None:
            return text_node(
                md_tr(t"admin-sync-needs-server = `{spec}` changes one server's commands. Run it in that server.")
            )
        if not guilds:
            if spec == "~":
                synced = await tree.sync(guild=request.guild)
            elif spec == "*":
                assert request.guild is not None
                tree.copy_global_to(guild=request.guild)
                synced = await tree.sync(guild=request.guild)
            elif spec == "^":
                tree.clear_commands(guild=request.guild)
                await tree.sync(guild=request.guild)
                synced = []
            else:
                synced = await tree.sync()

            scope = "global" if spec is None else "guild"
            count = len(synced)
            return text_node(
                md_tr(t"""
                admin-synced-commands = {{ {scope} ->
                    [guild] Synced {count} commands to the current guild.
                   *[global] Synced {count} commands globally.
                }}
                """)
            )

        ret = 0
        for guild in guilds:
            try:
                await tree.sync(guild=guild)
            except discord.HTTPException:
                pass
            else:
                ret += 1

        synced = ret
        total = len(guilds)
        return text_node(md_tr(t"admin-synced-the-tree-to = Synced the tree to {synced}/{total}."))


async def setup(bot: squid.bot.app.RedstoneSquid):
    """Called by discord.py when the cog is added to the bot via bot.load_extension."""
    await bot.add_cog(Admin(bot))
