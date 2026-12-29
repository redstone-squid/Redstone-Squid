"""Voting commands, and the listener that voids a banned person's ballots."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Self, override

import discord
from discord import app_commands

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot._types import GuildMessageable
from squid.bot.accounts.identity import ensure_account
from squid.bot.events.spec import DomainEventSubscriptions
from squid.bot.events.spec import extension as domain_events_extension
from squid.bot.message_actions import MessageAction
from squid.bot.routes import AppRequest
from squid.bot.ui import text_node
from squid.bot.voting.actors import resolve_actor
from squid.bot.voting.controls import (
    choose_option,
    choose_options,
    my_vote,
    withdraw_vote,
)
from squid.bot.voting.event_handlers import PostSubmittedBuildHandler
from squid.bot.voting.poll_composer import (
    DEFAULT_POLL_CHOICES,
    MAX_POLL_DESCRIPTION_LENGTH,
    SCOPE_CHOICES,
    VISIBILITY_CHOICES,
    PollComposer,
    PollDraft,
)
from squid.bot.voting.poll_list import PollListScreen
from squid.bot.voting.poll_manage import PollManageScreen
from squid.bot.voting.poll_review import PollReviewScreen
from squid.bot.voting.poll_voters import PollVotersScreen
from squid.bot.voting.publisher import DiscordPollPublisher
from squid.bot.voting.reactions import VoteReactionHandler
from squid.bot.voting.spec import VotingExports, extension
from squid.core.accounts.domain import IdentityProvider
from squid.core.i18n import tr
from squid.core.permissions.domain.catalogue import (
    VOTE_NETWORK_CREATE,
    VOTE_POLL_CREATE,
)
from squid.core.voting.domain import PollScope, VoteKind, VoteMenu, Voter, VoteStatus, VoteVisibility
from squid.core.voting.errors import InvalidVoteConfigurationError
from squid_ui.ext.discord import Choice, Cog, CommandResult, Option, PressEvent, Request, Response
from squid_ui.ext.discord.commands import to_locale_str

if TYPE_CHECKING:
    import squid.bot.app
    from squid.bot.app import RedstoneSquid


class VoteCog[BotT: squid.bot.app.RedstoneSquid](Cog[BotT]):
    """Expose voting commands and own voting's reaction and domain-event handlers."""

    def __init__(self, bot: BotT, domain_events: DomainEventSubscriptions) -> None:
        super().__init__(bot)
        self._domain_events = domain_events
        self._detach_domain_events: Callable[[], Awaitable[None]] | None = None
        self.publisher = DiscordPollPublisher(bot)
        self.reactions = VoteReactionHandler(bot)

    @override
    async def cog_load(self) -> None:
        self.reactions.start()
        self._detach_domain_events = self._domain_events.subscribe(
            {
                "build.review_requested": PostSubmittedBuildHandler(self.bot).handle,
                "build.submitted": PostSubmittedBuildHandler(self.bot).handle,
            }
        )

    @override
    async def cog_unload(self) -> None:
        if self._detach_domain_events is not None:
            await self._detach_domain_events()
            self._detach_domain_events = None
        await self.reactions.close()

    @Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User | discord.Member) -> None:
        """Void the banned person's ballots in the sessions this guild weighs, even if they were not a member."""
        # A cached answer could miss an account linked, and voted with, moments before the ban.
        account_id = await self.bot.current_application().accounts.account_id_for_identity(
            IdentityProvider.DISCORD, str(user.id)
        )
        voters = [Voter.discord(user.id)] if account_id is None else [Voter.account(account_id), Voter.discord(user.id)]
        for voter in voters:
            for session in await self.bot.current_application().votes.void_ballots(voter, guild.id):
                await self.bot.refresh_posts("vote_session", str(session.id))

    @sd.command(
        name=to_locale_str(tr(t"command-poll-name = poll")),
        description=to_locale_str(tr(t"command-poll-help = Ask people a question and let them vote.")),
        defer="private",
        options={
            "question": Option(
                name=tr(t"poll-command-question-name = question"),
                description=tr(t"poll-command-question = What to ask. Leave empty to open a form."),
            ),
            "description": Option(
                name=tr(t"poll-command-description-name = description"),
                description=tr(t"poll-command-description = Details to show under the question. Default: none."),
            ),
            "choices": Option(
                name=tr(t"poll-command-choices-name = choices"),
                description=tr(
                    t"poll-command-choices = 2 to 10 choices separated by commas, like: 🔴 Red, 🔵 Blue. Default: Yes, No."
                ),
            ),
            "multiple": Option(
                name=tr(t"poll-command-multiple-name = multiple"),
                description=tr(t"poll-command-multiple = Let people pick more than one choice. Default: no."),
            ),
            "duration": Option(
                name=tr(t"poll-command-duration-name = duration"),
                description=tr(t"poll-command-duration = Voting time, like 30m, 2h15m or 2 days. Default: 24h."),
            ),
            "visibility": Option(
                name=tr(t"poll-command-results-name = results"),
                description=tr(t"poll-command-results = How results show. Default: live, anonymous."),
                choices=[Choice(value.value, label) for value, label in VISIBILITY_CHOICES],
            ),
            "scope": Option(
                name=tr(t"poll-command-where-name = where"),
                description=tr(t"poll-command-where = Where to post. Default: this channel."),
                choices=[Choice(value.value, label) for value, label in SCOPE_CHOICES],
            ),
            "preview": Option(
                name=tr(t"poll-command-preview-name = preview"),
                description=tr(t"poll-command-preview = Check the poll before posting it. Default: yes."),
            ),
        },
    )
    @app_commands.guild_only()
    async def poll(
        self,
        request: Request[Self, BotT],
        question: app_commands.Range[str, 1, 300] | None = None,
        description: app_commands.Range[str, 1, MAX_POLL_DESCRIPTION_LENGTH] | None = None,
        choices: app_commands.Range[str, 1, 1000] = DEFAULT_POLL_CHOICES,
        multiple: bool = False,
        duration: str = "24h",
        visibility: str = VoteVisibility.ANONYMOUS_LIVE,
        scope: str = PollScope.GUILD,
        preview: bool = True,
    ) -> CommandResult:
        """Open the composer to check a poll and post it, or post a complete one that fits right away without a preview."""
        guild = request.guild
        channel = request.channel
        if guild is None or not isinstance(channel, GuildMessageable):
            return None
        account_id = await ensure_account(request)
        permissions = self.bot.current_application().permissions
        allowed = (
            await permissions.check(await self.bot.actors.resolve(request), VOTE_POLL_CREATE, VOTE_NETWORK_CREATE)
        ).allowed_nodes
        if VOTE_POLL_CREATE.name not in allowed:
            return Response(
                text_node(tr(t"poll-command-denied = You don't have permission to create polls in this server.")),
                audience="personal",
            )
        if scope == PollScope.NETWORK and VOTE_NETWORK_CREATE.name not in allowed:
            return Response(
                text_node(
                    tr(t"poll-command-network-denied = You don't have permission to post polls to every server.")
                ),
                audience="personal",
            )

        async def resolve_options(lines: tuple[str, ...]) -> VoteMenu:
            return await self.publisher.resolve_options(guild.id, lines)

        async def publish(draft: PollDraft, menu: VoteMenu, duration_seconds: int) -> None:
            subject = await self.bot.actors.resolve(request, refresh=True)
            if subject.account_id != account_id:
                command = request.mention("poll")
                raise InvalidVoteConfigurationError(
                    tr(t"poll-account-switched = Your linked account changed. Run {command} again.")
                )
            if draft.scope is PollScope.NETWORK:
                if not (await permissions.check(subject, VOTE_NETWORK_CREATE)).allowed:
                    raise InvalidVoteConfigurationError(
                        tr(
                            t"bot-voting-vote-you-may-no-longer-publish-a-poll = You no longer have permission to "
                            t"post polls to every server."
                        )
                    )
                subject = replace(subject, capabilities=subject.capabilities | {VOTE_NETWORK_CREATE.name})
            await self.publisher.create_and_publish(
                actor=subject,
                channel=channel,
                question=draft.question,
                description=draft.description,
                visibility=draft.visibility,
                duration_seconds=duration_seconds,
                menu=menu,
                scope=draft.scope,
                role_weights=draft.role_weights,
                multiple_choice=draft.multiple_choice,
            )

        composer = PollComposer(
            resolve_options,
            publish,
            author_discord_id=request.user.id,
            guild_id=guild.id,
            channel_id=channel.id,
            allow_network=VOTE_NETWORK_CREATE.name in allowed,
        )
        draft = PollDraft(
            question=question or "",
            description=description or "",
            duration=duration,
            choices=choices,
            visibility=VoteVisibility(visibility),
            scope=PollScope(scope),
            multiple_choice=multiple,
            role_weights=tuple(
                await self.bot.current_application().votes.list_role_weights(guild.id, VoteKind.GENERIC)
            ),
        )
        await composer.revise(draft)
        if composer.ready and not composer.shortened and not preview:
            await composer.post()
            if composer.posted:
                return Response(composer.posted_notice(), audience="personal")
        return composer

    @sd.command(
        name=to_locale_str(tr(t"command-polls-name = polls")),
        description=to_locale_str(tr(t"command-polls-help = Find this server's open and recent polls.")),
        defer="private",
    )
    @app_commands.guild_only()
    async def polls(self, request: Request[Self, BotT]) -> CommandResult:
        """List the polls the caller can see in this server."""
        return await PollListScreen.open(request)

    @sd.command(
        name=to_locale_str(tr(t"command-poll-review-name = poll-review")),
        description=to_locale_str(tr(t"command-poll-review-help = Settle polls whose votes couldn't all be counted")),
        defer="private",
    )
    @app_commands.guild_only()
    async def poll_review(self, request: Request[Self, BotT]) -> CommandResult:
        """Open the polls waiting for staff in this server."""
        return await PollReviewScreen.open(request)

    async def message_actions(self, request: AppRequest, message: discord.Message) -> Sequence[MessageAction]:
        """Offer who voted, when the poll shows it, then what the caller may do as its author or staff."""
        application = self.bot.current_application()
        snapshot = await application.votes.get_session_for_message(message.id)
        if snapshot is None or snapshot.poll is None or not isinstance(request.user, discord.Member):
            return ()
        actions: list[MessageAction] = []
        if snapshot.names_voters and snapshot.selections:
            actions.append(
                ui.action(
                    tr(t"vote-controls-who-voted = Who voted"),
                    partial(self._show_voters, message.id),
                    key="who-voted",
                )
            )
        account_id = await self.bot.account_ids.resolve(lambda: application.accounts, request.user.id)
        actor = await resolve_actor(self.bot, request.user, account_id=account_id)
        if snapshot.is_open and snapshot.can_close(actor) is None:
            actions.append(
                ui.action(
                    tr(t"vote-controls-manage-poll = Manage poll"),
                    PollManageScreen.open.bind(poll_id=snapshot.id),
                    key="manage-poll",
                    in_place=True,
                )
            )
        elif snapshot.status is VoteStatus.REVIEW and snapshot.can_review_poll(actor, recount_only=True):
            actions.append(
                ui.action(
                    tr(t"vote-controls-review-poll = Review poll"),
                    PollReviewScreen.open.bind(poll_id=snapshot.id),
                    key="review-poll",
                    in_place=True,
                )
            )
        return actions

    async def _show_voters(self, message_id: int, event: PressEvent[RedstoneSquid]) -> None:
        """List the votes as they are now, which may have changed since the button appeared."""
        application = self.bot.current_application()
        snapshot = await application.votes.get_session_for_message(message_id)
        if snapshot is None or not snapshot.names_voters or not snapshot.selections:
            gone = tr(t"poll-voters-none = There are no votes to show on this poll right now.")
            await event.context.respond(text_node(gone), audience="personal")
            return
        await event.context.respond(await PollVotersScreen.load(application.accounts, snapshot))


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    ctx = bot.extension_manager.setup_context(extension)
    cog = VoteCog(bot, ctx.require(domain_events_extension))
    await bot.add_cog(cog)
    ctx.publish(VotingExports(recount=cog.reactions))
    bot.ui_router.mount(
        __name__,
        choose_option,
        choose_options,
        my_vote,
        withdraw_vote,
        PollManageScreen.open,
        PollReviewScreen.open,
    )


async def teardown(bot: squid.bot.app.RedstoneSquid) -> None:
    bot.ui_router.unmount(__name__)
