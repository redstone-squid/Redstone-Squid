"""Award the configured Redstoner role from community messages and expose role controls."""

import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, Self, override

import anyio
import discord
from discord import app_commands

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot._types import GuildMessageable
from squid.bot.i18n import resolve_locale
from squid.bot.routes import AppMatch, AppRequest, AppRoutes
from squid.bot.ui import text_node, tr
from squid.bot.utils.permissions import Grants, enforce, hide_unless, requires_grant
from squid.core.community.application import RedstonerService
from squid.core.community.domain import RedstonerDecisionKind, RedstonerPolicy
from squid.core.i18n import localization_for
from squid.core.permissions.domain.catalogue import REDSTONER_PANEL_MANAGE, REDSTONER_ROLE_RESYNC
from squid_i18n import md_tr
from squid_ui.ext.discord import Cog, CommandResult, Request, Response, ResponseSpec, ScopeKind, Screen, SessionSpec
from squid_ui.ext.discord.commands import to_locale_str
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.routing import Proceed

logger = logging.getLogger(__name__)

router = AppRoutes()


if TYPE_CHECKING:
    import squid.bot.app


async def owner_guild_only(request: AppRequest, match: AppMatch, proceed: Proceed) -> Any:
    if request.interaction is None or request.interaction.guild is None:
        return None
    if request.interaction.guild.id != request.client.owner_server_id:
        return None
    return await proceed()


redstoner_roles = router.group("/redstoner-roles")
redstoner_roles.add_middleware(owner_guild_only, key="owner-guild")


@redstoner_roles.route("/self/remove")
async def remove_own_redstoner_role(request: AppRequest) -> None:
    """Temporarily remove the member's Redstoner role, announce it, and restore it after ten seconds.

    The route middleware limits this action to the owner guild. The role comes back even if
    the announcement fails or the wait is interrupted, unless Discord refuses to add it.
    """
    interaction = request.interaction
    assert interaction is not None and interaction.guild is not None
    member = interaction.user
    assert isinstance(member, discord.Member)
    client = request.client
    community = await client.current_application().settings.get_runtime()
    redstoner_role = interaction.guild.get_role(community.redstoner_role_id)
    if redstoner_role is None or redstoner_role not in member.roles:
        await request.respond(
            text_node(tr(t"redstoner-role-not-held = You do not have the redstoner role.")), audience="personal"
        )
        return

    channel = await client.get_or_fetch_messageable_channel(community.redstoner_corner_channel_id)
    owner_id = client.owner_id
    await member.remove_roles(redstoner_role)
    try:
        if channel is not None and owner_id is not None:
            await request.scope.send(
                channel,
                text_node(_removed_role_notice(owner_id, member.id)),
                localization=request.localization,
                allowed_mentions=discord.AllowedMentions(
                    everyone=False,
                    users=(discord.Object(owner_id), member),
                    roles=False,
                    replied_user=False,
                ),
            )
        await anyio.sleep(10)
    finally:
        with anyio.CancelScope(shield=True):
            await member.add_roles(redstoner_role)

    await request.respond(
        text_node(_restored_role_notice(member.id)),
        audience="personal",
    )


type PanelPublisher = Callable[[], Awaitable[None]]


class RedstonerScreen(Screen):
    """A Redstoner deployment screen that ends when replaced or timed out."""

    policy = ResponseSpec(timeout=300, session=SessionSpec("redstoner", scope=ScopeKind.USER_GUILD))

    def __init__(
        self,
        *,
        guild_id: int,
        role_id: int,
        source_channel_id: int,
        grants: Grants,
        publish_panel: PanelPublisher,
    ) -> None:
        self._guild_id = guild_id
        self._role_id = role_id
        self._source_channel_id = source_channel_id
        self.grants = grants
        self._publish_panel = publish_panel

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        role_mention = ui.mention(self._role_id, kind="role")
        source_channel_mention = ui.mention(self._source_channel_id, kind="channel")
        actions: list[ui.semantic.Action] = []
        if REDSTONER_PANEL_MANAGE in self.grants:
            actions.append(
                ui.action(tr(t"give-redstoner-deploy-role-controls = Deploy role controls"), self._deploy, key="deploy")
            )
        return (
            ui.section(
                ui.fields(
                    ui.field(
                        tr(t"give-redstoner-role = Role"),
                        md_tr(t"give-redstoner-value = {role_mention}"),
                    ),
                    ui.field(
                        tr(t"give-redstoner-source-channel = Source channel"),
                        md_tr(t"give-redstoner-value-2 = {source_channel_mention}"),
                    ),
                    ui.field(tr(t"give-redstoner-server = Server"), str(self._guild_id)),
                ),
                title=ui.heading(tr(t"give-redstoner-redstoner-automation = Redstoner automation")),
            ),
            ui.actions(*actions, key="redstoner-admin-actions", overflow="menu"),
        )

    @requires_grant(
        REDSTONER_PANEL_MANAGE,
        denied=tr(t"redstoner-deploy-forbidden = You are no longer allowed to deploy Redstoner controls."),
    )
    async def _deploy(self, event: ui.PressEvent) -> None:
        await self._publish_panel()
        await event.notice(tr(t"give-redstoner-redstoner-role-controls = Redstoner role controls deployed."))


class GiveRedstoner[BotT: squid.bot.app.RedstoneSquid](Cog[BotT]):
    def __init__(self, bot: BotT):
        super().__init__(bot)

    @Cog.listener("on_message")
    async def give_redstoner(self, message: discord.Message):
        await self.give_redstoner_from_message(message)

    @sd.command(
        name=to_locale_str(tr(t"command-redstoner-name = redstoner")),
        description=to_locale_str(tr(t"command-redstoner-help = Inspect and deploy Redstoner automation")),
        defer="private",
    )
    @app_commands.guild_only()
    @hide_unless(manage_roles=True)
    async def redstoner(self, request: Request[Self, BotT]) -> CommandResult:
        """Open deployment status for the configured owner server."""
        await enforce(request, REDSTONER_PANEL_MANAGE, REDSTONER_ROLE_RESYNC, mode="any")
        guild = request.guild
        if guild is None or guild.id != self.bot.owner_server_id:
            return Response(
                text_node(tr(t"redstoner-control-bot-only = This is only available in the bot's home server.")),
                audience="personal",
            )

        async def publish_panel() -> None:
            channel = request.channel
            assert isinstance(channel, GuildMessageable)
            await self.ui.send(
                channel,
                [
                    ui.paragraph(tr(t"redstoner-panel-title = Redstoner role controls")),
                    ui.actions(
                        ui.routed_action(
                            tr(t"redstoner-panel-remove = I'm not a redstoner"),
                            remove_own_redstoner_role.custom_id(),
                            key="remove-redstoner",
                            tone=ui.Tone.DANGER,
                        ),
                        key="redstoner-actions",
                        overflow="menu",
                    ),
                ],
                localization=request.localization,
            )

        community = await self.bot.current_application().settings.get_runtime()
        return RedstonerScreen(
            guild_id=guild.id,
            role_id=community.redstoner_role_id,
            source_channel_id=community.redstoner_corner_channel_id,
            grants=await Grants.load(request, REDSTONER_PANEL_MANAGE),
            publish_panel=publish_panel,
        )

    async def give_redstoner_from_message(self, message: discord.Message) -> None:
        """Give the redstoner role to a user based on a Starboard message."""
        if message.guild is None or message.guild.id != self.bot.owner_server_id:
            return
        community = await self.bot.recent_runtime_settings()
        if not community.redstoner_enabled:
            return
        service = RedstonerService(
            RedstonerPolicy(
                community.redstoner_starboard_author_id,
                community.redstoner_starboard_channel_id,
            )
        )
        decision = service.evaluate(
            author_id=message.author.id,
            channel_id=message.channel.id,
            mentioned_user_ids=[mention.id for mention in message.mentions],
            content=message.content,
        )
        if decision.kind is RedstonerDecisionKind.IGNORE:
            return

        localization = localization_for(await resolve_locale(message, self.bot))
        if decision.kind is RedstonerDecisionKind.MALFORMED:
            reason = ui.plain(decision.reason)
            url = ui.text_link(message.jump_url, message.jump_url)
            await self.ui.send(
                message.channel, text_node(md_tr(t"give-redstoner-in = {reason} in {url}")), localization=localization
            )
            return

        assert decision.member_id is not None
        assert decision.source_message_url is not None
        member = next(mention for mention in message.mentions if mention.id == decision.member_id)
        if not isinstance(member, discord.Member):
            logger.warning("User %s earned the redstoner role but is not in the server", member.id)
            return
        redstoner_role = message.guild.get_role(community.redstoner_role_id)
        if redstoner_role is None:
            await self.ui.send(
                message.channel,
                text_node(tr(t"give-redstoner-could-not-find-the-redstoner = Could not find the redstoner role.")),
                localization=localization,
            )
            return
        await member.add_roles(redstoner_role)
        await self.ui.send(message.channel, text_node(_role_granted_notice(member.id)), localization=localization)
        channel = await self.bot.get_or_fetch_messageable_channel(community.redstoner_announcement_channel_id)
        if channel is None:
            logger.warning(
                "Redstoner announcement channel %s is unavailable", community.redstoner_announcement_channel_id
            )
            return
        await self.ui.send(
            channel,
            ui.paragraph(_role_award_notice(member.id, redstoner_role.id, decision.source_message_url)),
            localization=localization,
            allowed_mentions=discord.AllowedMentions(roles=False, users=(member,), everyone=False),
        )


def _removed_role_notice(owner_id: int, member_id: int) -> ui.TextLike:
    owner = ui.mention(owner_id)
    member = ui.mention(member_id)
    return md_tr(t"redstoner-role-self-removed = {owner}, {member} has removed their own redstoner role.")


def _restored_role_notice(member_id: int) -> ui.TextLike:
    member = ui.mention(member_id)
    return md_tr(t"redstoner-role-restored = {member} — just kidding, here is your role back.")


def _role_granted_notice(member_id: int) -> ui.TextLike:
    member = ui.mention(member_id)
    return md_tr(t"give-redstoner-gave-the-redstoner-role = Gave {member} the redstoner role.")


def _role_award_notice(member_id: int, role_id: int, destination: str) -> ui.TextLike:
    member = ui.mention(member_id)
    role = ui.mention(role_id, kind="role")
    url = ui.text_link(destination, destination)
    return md_tr(
        t"redstoner-role-earned = Hi {member}, you received the {role} role after reaching 15 upvotes in {url}.",
    )


async def setup(bot: squid.bot.app.RedstoneSquid):
    await bot.add_cog(GiveRedstoner(bot))
    bot.ui_router.mount(__name__, remove_own_redstoner_role)


async def teardown(bot: squid.bot.app.RedstoneSquid) -> None:
    bot.ui_router.unmount(__name__)
