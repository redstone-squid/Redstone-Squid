"""Voting commands, and the gateway listeners that keep voter memberships current."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Literal, Self, override

import discord
from discord import app_commands
from whenever import Instant

import squid_ui.ext.discord as sd
from squid.bot._types import GuildMessageable
from squid.bot.accounts.identity import ensure_account
from squid.bot.actors import has_manage_server, invocation_context
from squid.bot.events.spec import DomainEventSubscriptions
from squid.bot.events.spec import extension as domain_events_extension
from squid.bot.ui import error_node, text_node
from squid.bot.voting.actors import resolve_actor
from squid.bot.voting.controls import close_poll, confirm_close_poll, my_vote, withdraw_vote
from squid.bot.voting.event_handlers import DeleteVotedMessageHandler, PostSubmittedBuildHandler
from squid.bot.voting.members import VoterMemberSync
from squid.bot.voting.poll_composer import (
    DEFAULT_POLL_CHOICES,
    SCOPE_CHOICES,
    VISIBILITY_CHOICES,
    PollComposer,
    PollDraft,
    parse_poll_duration,
)
from squid.bot.voting.publisher import DiscordPollPublisher
from squid.bot.voting.reactions import VoteReactionHandler
from squid.bot.voting.sessions import start_delete_log_vote
from squid.bot.voting.spec import VotingExports, extension
from squid.core.i18n import tr
from squid.core.permissions.domain.catalogue import (
    VOTE_NETWORK_CLOSE_ANY,
    VOTE_NETWORK_CREATE,
    VOTE_NETWORK_RECOUNT,
    VOTE_POLL_CLOSE_ANY,
    VOTE_POLL_CREATE,
    VOTE_POLL_RECOUNT,
)
from squid.core.voting.domain import PollScope, VoteMenu, Voter, VoteStatus, VoteVisibility
from squid.core.voting.errors import InvalidVoteConfigurationError
from squid_i18n import Text
from squid_ui.ext.discord import Choice, Cog, CommandResult, Option, Request, Response
from squid_ui.ext.discord.commands import to_locale_str

if TYPE_CHECKING:
    import squid.bot.app


class VoteCog[BotT: squid.bot.app.RedstoneSquid](Cog[BotT]):
    """Expose voting commands and own voting's reaction and domain-event handlers."""

    def __init__(self, bot: BotT, domain_events: DomainEventSubscriptions) -> None:
        super().__init__(bot)
        self._domain_events = domain_events
        self._detach_domain_events: Callable[[], Awaitable[None]] | None = None
        self.publisher = DiscordPollPublisher(bot)
        self.members = VoterMemberSync(bot)
        self.reactions = VoteReactionHandler(bot, self.members)

    @override
    async def cog_load(self) -> None:
        self.reactions.start()
        self._detach_domain_events = self._domain_events.subscribe(
            {
                "build.review_requested": PostSubmittedBuildHandler(self.bot).handle,
                "build.submitted": PostSubmittedBuildHandler(self.bot).handle,
                "vote_session.closed": DeleteVotedMessageHandler(self.bot).handle,
            }
        )

    @override
    async def cog_unload(self) -> None:
        if self._detach_domain_events is not None:
            await self._detach_domain_events()
            self._detach_domain_events = None
        await self.reactions.close()

    @Cog.listener()
    async def on_guild_available(self, guild: discord.Guild) -> None:
        await self.members.reconcile(guild)

    @Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        await self.members.record((member,))

    @Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if before.roles != after.roles or has_manage_server(before) != has_manage_server(after):
            await self.members.record((after,))

    @Cog.listener()
    async def on_raw_member_remove(self, payload: discord.RawMemberRemoveEvent) -> None:
        await self.members.forget(payload.guild_id, payload.user.id)

    @Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User | discord.Member) -> None:
        """Void the banned member's ballots in the sessions this guild weighs."""
        account_id = await self.bot.account_ids.resolve(lambda: self.bot.current_application().accounts, user.id)
        voters = [Voter.discord(user.id)] if account_id is None else [Voter.account(account_id), Voter.discord(user.id)]
        for voter in voters:
            for session in await self.bot.current_application().votes.void_ballots(voter, guild.id):
                await self.bot.refresh_posts("vote_session", str(session.id))

    @sd.command(
        name=to_locale_str(tr(t"command-poll-name = poll")),
        description=to_locale_str(tr(t"command-poll-help = Ask a question that people answer by reacting.")),
        defer="private",
        options={
            "question": Option(
                name=tr(t"poll-command-question-name = question"),
                description=tr(t"poll-command-question = What to ask. Leave empty to write the poll in a form."),
            ),
            "choices": Option(
                name=tr(t"poll-command-choices-name = choices"),
                description=tr(
                    t"poll-command-choices = 2 to 10 choices separated by commas, like: 🔴 Red, 🔵 Blue. Default: Yes, No."
                ),
            ),
            "duration": Option(
                name=tr(t"poll-command-duration-name = duration"),
                description=tr(
                    t"poll-command-duration = How long voting lasts, like 30m, 2h15m or 2 days. Default: 24h."
                ),
            ),
            "visibility": Option(
                name=tr(t"poll-command-results-name = results"),
                description=tr(
                    t"poll-command-results = When totals show and whether voters are named. Default: live, anonymous."
                ),
                choices=[Choice(value.value, label) for value, label, _ in VISIBILITY_CHOICES],
            ),
            "scope": Option(
                name=tr(t"poll-command-where-name = where"),
                description=tr(
                    t"poll-command-where = This channel, or also every server if you're allowed. Default: this channel."
                ),
                choices=[Choice(value.value, label) for value, label, _ in SCOPE_CHOICES],
            ),
            "preview": Option(
                name=tr(t"poll-command-preview-name = preview"),
                description=tr(
                    t"poll-command-preview = See and edit the poll before posting it. Default: post right away."
                ),
            ),
        },
    )
    @app_commands.guild_only()
    async def poll(
        self,
        request: Request[Self, BotT],
        question: app_commands.Range[str, 1, 300] | None = None,
        choices: app_commands.Range[str, 1, 1000] = DEFAULT_POLL_CHOICES,
        duration: str = "24h",
        visibility: str = VoteVisibility.ANONYMOUS_LIVE,
        scope: str = PollScope.GUILD,
        preview: bool = False,
    ) -> CommandResult:
        """Post a complete poll, or open the composer to finish, fix or preview it."""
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

        async def publish(draft: PollDraft, menu: VoteMenu) -> None:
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
                visibility=draft.visibility,
                duration_seconds=draft.duration_seconds,
                menu=menu,
                scope=draft.scope,
            )

        composer = PollComposer(
            resolve_options,
            publish,
            author_discord_id=request.user.id,
            channel_id=channel.id,
            allow_network=VOTE_NETWORK_CREATE.name in allowed,
        )
        draft = PollDraft(
            question=question or "",
            choices=choices,
            visibility=VoteVisibility(visibility),
            scope=PollScope(scope),
        )
        problem = None
        try:
            draft = replace(draft, duration_seconds=parse_poll_duration(duration))
        except InvalidVoteConfigurationError as error:
            problem = Text(error.message)
        await composer.revise(draft)
        if problem is not None:
            composer.problem = problem
        elif composer.ready and not preview:
            await composer.post()
            if composer.posted:
                return Response(composer.posted_notice(), audience="personal")
        return composer

    @sd.command(
        name=tr(t"command-poll-review-name = poll-review"),
        description=tr(t"command-poll-review-help = Inspect a paused poll or confirm a review decision."),
        defer="private",
        options={
            "poll_id": Option(
                name=tr(t"poll-review-poll-id-name = poll_id"),
                description=tr(t"poll-review-poll-id-help = Poll to review. Omit to list paused polls."),
            ),
            "action": Option(
                name=tr(t"poll-review-action-name = action"),
                description=tr(t"poll-review-action-help = Review decision to inspect or confirm."),
                choices=[
                    Choice("inspect", tr(t"poll-review-action-inspect = Inspect")),
                    Choice("retry", tr(t"poll-review-action-retry = Retry")),
                    Choice("finalize", tr(t"poll-review-action-finalize = Finalize")),
                    Choice("reopen", tr(t"poll-review-action-reopen = Reopen")),
                    Choice("void", tr(t"poll-review-action-void = Void")),
                ],
            ),
            "revision": Option(
                name=tr(t"poll-review-revision-name = revision"),
                description=tr(t"poll-review-revision-help = Count revision shown by the inspection."),
            ),
            "reason": Option(
                name=tr(t"poll-review-reason-name = reason"),
                description=tr(t"poll-review-reason-help = Reason for finalizing, reopening, or voiding the poll."),
            ),
            "duration": Option(
                name=tr(t"poll-review-duration-name = duration"),
                description=tr(t"poll-review-duration-help = Voting time to add when reopening the poll."),
            ),
        },
    )
    @app_commands.guild_only()
    async def poll_review(
        self,
        request: Request[Self, BotT],
        poll_id: int | None = None,
        action: Literal["inspect", "retry", "finalize", "reopen", "void"] = "inspect",
        revision: int | None = None,
        reason: str = "",
        duration: str = "",
    ) -> CommandResult:
        if not isinstance(request.user, discord.Member):
            return text_node(tr(t"poll-review-server-required = Use this command in the poll's server."))
        account = await self.bot.account_ids.resolve(lambda: self.bot.current_application().accounts, request.user.id)
        actor = await resolve_actor(self.bot, request.user, account_id=account or 0)
        if poll_id is None:
            if (
                not account
                or actor.guild_id is None
                or not actor.capabilities.intersection(
                    node.name
                    for node in (VOTE_POLL_CLOSE_ANY, VOTE_POLL_RECOUNT, VOTE_NETWORK_CLOSE_ANY, VOTE_NETWORK_RECOUNT)
                )
            ):
                return text_node(
                    tr(t"poll-review-permission-required = Poll review permission in this server is required.")
                )
            pending = await self.bot.current_application().votes.pending_reviews(actor.guild_id)
            ids = ", ".join(map(str, pending)) or tr(t"poll-review-none = none")
            return text_node(tr(t"poll-review-pending = Polls awaiting review: {ids}"))
        snapshot = await self.bot.current_application().votes.get_session(poll_id)
        if (
            not account
            or snapshot is None
            or snapshot.poll is None
            or not snapshot.can_review_poll(actor, recount_only=action in ("inspect", "retry"))
        ):
            return text_node(
                tr(t"poll-review-owning-server-required = Poll management permission in the owning server is required.")
            )
        poll = snapshot.poll
        if snapshot.status is not VoteStatus.REVIEW:
            return text_node(tr(t"poll-review-not-pending = This poll is not awaiting review."))
        if action == "inspect" or revision != poll.count_revision:
            missing = ", ".join(str(card) for card in poll.unreadable_cards) or tr(t"poll-review-none = none")
            readable = ", ".join(
                f"https://discord.com/channels/{card.guild_id}/{card.channel_id}/{card.id}"
                for card in snapshot.messages
                if card.id not in poll.unreadable_cards
            ) or tr(t"poll-review-none = none")
            tallies = ", ".join(f"{option}: {score:g}" for option, score in snapshot.weighted_tallies().items()) or tr(
                t"poll-review-no-ballots = no ballots"
            )
            question = poll.question
            count_revision = poll.count_revision
            return text_node(
                tr(t"""
                poll-review-summary = Poll {poll_id!s} · {question}
                    Collected weighted totals: {tallies}
                    Readable cards: {readable}
                    Unreadable card IDs: {missing}. Changes visible only on those cards may be absent.
                    Confirm with revision {count_revision!s}. Retry reads current reactions. Finalize seals these ballots. Reopen announces a new deadline (supply duration). Void discards the result. Supply a reason for finalize, reopen or void.
                """)
            )
        try:
            votes = self.bot.application_for(actor).votes
            match action:
                case "retry":
                    result = await votes.retry_poll_count(snapshot, recount=self.reactions.count_cards)
                case "reopen":
                    deadline = Instant.now().add(seconds=parse_poll_duration(duration))
                    result = await votes.reopen_poll(snapshot, reason=reason, deadline=deadline)
                case "finalize":
                    result = await votes.finalize_poll(snapshot, reason=reason)
                case "void":
                    result = await votes.void_poll(snapshot, reason=reason)
        except InvalidVoteConfigurationError as error:
            return text_node(error.message)
        if result.rejection or result.session is None:
            return text_node(tr(t"poll-review-changed = The poll changed. Inspect it again before confirming."))
        await self.bot.refresh_posts("vote_session", str(poll_id))
        status = result.session.status.value
        return text_node(
            tr(t"""
            poll-review-status = {{ {status} ->
                [open] Poll {poll_id!s} is open.
                [counting] Counting votes for poll {poll_id!s}.
                [review] Poll {poll_id!s} is awaiting review.
                [void] Poll {poll_id!s} was voided.
               *[closed] Poll {poll_id!s} is closed.
            }}
            """)
        )

    @sd.context_menu(name=to_locale_str(tr(t"command-vote-to-delete-name = Vote to Delete")), defer="private")
    async def delete_vote_context_menu(self, request: Request[Self, BotT], message: discord.Message) -> CommandResult:
        """Open a vote on deleting the message that was right-clicked."""
        if request.guild is None or message.guild != request.guild:
            return error_node(
                tr(t"bot-voting-vote-cannot-vote-on-this-message = Cannot vote on this message"),
                tr(t"vote-message-guild-mismatch = The message is not from this guild."),
            )

        author_account_id = await ensure_account(request)

        author = replace(invocation_context().effective.require_user(), account_id=author_account_id)
        await start_delete_log_vote(
            self.bot,
            context=invocation_context().with_actor(author),
            target_message=message,
        )
        return await request.respond(text_node(tr(t"bot-voting-vote-deletion-vote-opened = Deletion vote opened.")))


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    ctx = bot.extension_manager.setup_context(extension)
    cog = VoteCog(bot, ctx.require(domain_events_extension))
    await bot.add_cog(cog)
    ctx.publish(VotingExports(recount=cog.reactions))
    bot.ui_router.mount(__name__, close_poll, confirm_close_poll, my_vote, withdraw_vote)


async def teardown(bot: squid.bot.app.RedstoneSquid) -> None:
    bot.ui_router.unmount(__name__)
