"""Voting application services."""

import logging
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import replace
from typing import Literal

import anyio
from whenever import Instant

from squid.core.actors import Actor, UserActor, WorkerActor
from squid.core.conversations.reasons import VOTER_REASONS
from squid.core.errors import AuthorizationError, ValidationError
from squid.core.i18n import tr
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_VIEW_PENDING,
    VOTE_BUILD_CAST,
    VOTE_NETWORK_CLOSE_ANY,
    VOTE_NETWORK_CREATE,
    VOTE_NETWORK_RECOUNT,
    VOTE_POLL_CAST,
    VOTE_POLL_CLOSE_ANY,
    VOTE_POLL_CREATE,
    VOTE_POLL_RECOUNT,
)
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.voting.application.ports import VoteRepository, VoterGuildMembers, VoteUnitOfWork
from squid.core.voting.domain import (
    DEFAULT_GENERIC_EMOJIS,
    DEFAULT_VOTE_MENU,
    MAX_POLL_DURATION_SECONDS,
    MIN_POLL_DURATION_SECONDS,
    BallotChange,
    BuildVoteTarget,
    CastVoteResult,
    EmojiPreset,
    GuildMember,
    PollScope,
    ReviewFilters,
    ReviewSort,
    RoleWeight,
    StoredVoteMutation,
    Thresholds,
    VoteAlias,
    VoteChange,
    VoteChoice,
    VoteKind,
    VoteMenu,
    VoteOption,
    Voter,
    VoteRejection,
    VoteSessionSnapshot,
    VoteStatus,
    VoteVisibility,
)
from squid.core.voting.domain.models import VoteConfiguration
from squid.core.voting.errors import InvalidVoteConfigurationError
from squid.core.voting.schedules import PollSettings, ScheduledPoll

logger = logging.getLogger(__name__)

_CAST_NODES = {
    VoteKind.BUILD: VOTE_BUILD_CAST,
    VoteKind.BUILD_EDIT: VOTE_BUILD_CAST,
    VoteKind.GENERIC: VOTE_POLL_CAST,
}
"""The permission a voter needs for each kind of vote."""

_POLL_STAFF_NODES = (VOTE_POLL_CLOSE_ANY, VOTE_POLL_RECOUNT, VOTE_NETWORK_CLOSE_ANY, VOTE_NETWORK_RECOUNT)
"""Nodes that let someone other than the author close, recount, or review a poll."""


type FinalRecount = Callable[[int, int], Awaitable[tuple[bool, tuple[int, ...]]]]

RECENT_POLL_DAYS = 30
"""How long an ended poll stays in its servers' lists."""

GUILD_POLL_LIMIT = 100


class VoteService:
    """Check voter eligibility and manage voting sessions through the repository.

    A ballot is weighed once, when it is cast. Server polls use the roles
    the voter has there; build reviews use the voter's roles in the network's owner
    guild, which `members` looks up for votes cast elsewhere, so every frontend
    weighs them alike and refuses people that guild has banned. Role changes
    afterwards do not move a ballot, so a result can be explained from the ballots
    alone. The repository stores a ballot and any threshold closure together; this
    service commits the transaction.

    Results describe the resulting voting session. Publishing its Discord messages
    and acting on an approved build happen outside this service.
    """

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory[VoteUnitOfWork],
        build_owner_guild_id: int | None = None,
        members: VoterGuildMembers | None = None,
        actor: Actor,
    ):
        self._actor = actor
        self._uow_factory = uow_factory
        self._permissions = PermissionService(uow_factory=uow_factory)
        self._build_owner_guild_id = build_owner_guild_id
        self._members = members

    def _owner_guild_id(self, snapshot: VoteSessionSnapshot) -> int | None:
        """Return the guild whose role weights govern this session.

        Role ids only mean anything inside one guild, so a session shared across
        guilds has to pick one authority; otherwise any guild hosting a card could
        set its own multipliers and decide the shared outcome. Build reviews use the
        network's owner guild, and network polls have no authority at all.
        """
        if snapshot.kind in (VoteKind.BUILD, VoteKind.BUILD_EDIT):
            return self._build_owner_guild_id
        return snapshot.home_guild_id

    async def _home_member(
        self, actor: UserActor, snapshot: VoteSessionSnapshot, *, fresh: bool = False
    ) -> GuildMember | VoteRejection | None:
        """Return the actor as a member of the guild that weighs the session, if they are one.

        Someone acting in that guild brings their current roles along. For a build review
        opened anywhere else, Discord is asked about them, and a ban there is returned as a
        rejection. Call this before opening a unit of work, so that no transaction waits for
        Discord.
        """
        guild_id = self._owner_guild_id(snapshot)
        if guild_id is None:
            return None
        if actor.guild_id == guild_id and actor.discord_user_id is not None:
            return GuildMember(actor.discord_user_id, actor.discord_role_ids, actor.discord_guild_admin)
        if snapshot.home_guild_id is not None or self._members is None:
            return None
        member = await self._members.voter_member(guild_id, Voter.of(actor), fresh=fresh)
        # Without an account, roles count only when the voter reacts in that guild.
        return None if actor.account_id is None and isinstance(member, GuildMember) else member

    async def _voter(
        self, uow: VoteUnitOfWork, actor: UserActor, snapshot: VoteSessionSnapshot, member: GuildMember | None
    ) -> UserActor | VoteRejection:
        """Return the actor as `member` of the guild that weighs the session, if they may vote in it.

        A server poll takes the roles the voter has in its guild, so it
        refuses votes from anywhere else. A build review takes the voter's roles in the
        network's owner guild; without an account they count only when the voter
        reacts there. A network poll belongs to no guild and takes the actor as they are.

        The kind's cast permission is checked on that member, so a deny in the owner
        guild also keeps someone out of build reviews they open on the web.
        """
        owner_guild_id = self._owner_guild_id(snapshot)
        voter = actor
        if owner_guild_id is not None:
            if member is None and snapshot.home_guild_id is not None:
                return VoteRejection.WRONG_GUILD
            voter = UserActor(
                account_id=actor.account_id,
                discord_user_id=actor.discord_user_id if member is None else member.discord_user_id,
                guild_id=owner_guild_id,
                discord_role_ids=frozenset() if member is None else member.role_ids,
                discord_guild_admin=member is not None and member.manage_server,
                credential_scopes=actor.credential_scopes,
            )
        if not (await self._permissions.check(voter, _CAST_NODES[snapshot.kind], uow=uow)).allowed:
            return VoteRejection.NOT_ELIGIBLE
        if actor.account_id is not None and snapshot.kind in (VoteKind.BUILD, VoteKind.BUILD_EDIT):
            # Nobody reviews their own proposal. A new build's creators share in it, but
            # they may still vote on someone else's edit to it.
            owners = {snapshot.author_account_id}
            if isinstance(snapshot.target, BuildVoteTarget):
                owners |= await uow.votes.list_build_maintainers(snapshot.target.build_id)
            if actor.account_id in owners:
                return VoteRejection.OWN_REVIEW
        return voter

    async def _weigh(
        self, uow: VoteUnitOfWork, actor: UserActor, snapshot: VoteSessionSnapshot, member: GuildMember | None
    ) -> float | VoteRejection:
        """Return the actor's base weight in a session, before the option multiplier.

        Every voter in a network poll weighs 1. Elsewhere the highest multiplier among the roles
        `_voter` finds applies, or 1 when none has one. Staff vote at the same weight as everyone
        else; they settle a review with a decision instead. A poll brings its own multipliers.
        """
        voter = await self._voter(uow, actor, snapshot, member)
        if isinstance(voter, VoteRejection):
            return voter
        guild_id = self._owner_guild_id(snapshot)
        if guild_id is None:
            return 1.0
        weights = (
            await uow.votes.list_role_weights(guild_id, snapshot.kind)
            if snapshot.poll is None
            else snapshot.poll.role_weights
        )
        return max((weight.multiplier for weight in weights if weight.role_id in voter.discord_role_ids), default=1.0)

    async def base_weight(self, vote_session_id: int) -> float | VoteRejection:
        """Return the weight a ballot from the actor would get now, or why they cannot vote."""
        snapshot = await self.get_session(vote_session_id)
        if snapshot is None:
            return VoteRejection.NOT_FOUND
        if not snapshot.is_open:
            return VoteRejection.CLOSED
        actor = self._actor.require_user()
        member = await self._home_member(actor, snapshot)
        if isinstance(member, VoteRejection):
            return member
        async with self._uow_factory() as uow:
            return await self._weigh(uow, actor, snapshot, member)

    async def ensure_build_submission_vote(
        self,
        *,
        author_account_id: int,
        thresholds: Thresholds,
        staff_review_at: Instant,
        build_id: int,
        changes: Sequence[VoteChange],
        menu: VoteMenu = DEFAULT_VOTE_MENU,
    ) -> int:
        """Return the earliest review session for a build, creating one if none exists.

        The repository serializes creation per build so event retries and concurrent
        submission paths reuse the same session, including after it has closed.
        """
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            result = await uow.votes.get_or_create_build_submission_session(
                author_account_id=author_account_id,
                thresholds=thresholds,
                staff_review_at=staff_review_at,
                build_id=build_id,
                changes=changes,
                menu=menu.validated(VoteKind.BUILD),
            )
            await uow.commit()
            return result

    async def poll_timezone(self) -> str:
        async with self._uow_factory() as uow:
            return await uow.votes.poll_timezone(self._actor.require_account_id())

    async def scheduled_polls(self, *, cancel: int | None = None) -> Sequence[ScheduledPoll]:
        """Authors and staff with close permission may inspect or cancel drafts."""
        actor = self._actor.require_user()
        if actor.guild_id is None:
            raise AuthorizationError
        async with self._uow_factory() as uow:
            rows = await uow.votes.scheduled_polls(guild_id=actor.guild_id, schedule_id=cancel)
            allowed = (
                await self._permissions.check(actor, VOTE_POLL_CLOSE_ANY, VOTE_NETWORK_CLOSE_ANY, uow=uow)
            ).allowed_nodes
            visible = []
            for row in rows:
                permission = VOTE_NETWORK_CLOSE_ANY if row.settings.scope is PollScope.NETWORK else VOTE_POLL_CLOSE_ANY
                if (
                    row.account_id == actor.account_id and row.discord_id == actor.discord_user_id
                ) or permission.name in allowed:
                    visible.append(row)
            if cancel is not None:
                if not visible or not await uow.votes.remove_schedule(cancel):
                    return []
                await uow.commit()
            return visible

    async def due_polls(self) -> Sequence[ScheduledPoll]:
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            return await uow.votes.scheduled_polls(due=Instant.now())

    async def publication_failed(self, draft: ScheduledPoll, *, transient: bool) -> bool:
        """Return whether this worker should notify the author of a final failure."""
        self._actor.require_worker()
        retry = Instant.now().add(seconds=30 * 2**draft.failures) if transient and draft.failures < 4 else None
        async with self._uow_factory() as uow:
            changed = await uow.votes.retry_schedule(draft, retry)
            await uow.commit()
            return changed and retry is None

    async def create_generic_poll(
        self,
        *,
        question: str,
        visibility: VoteVisibility,
        duration_seconds: int,
        menu: VoteMenu,
        guild_id: int | None = None,
        scope: PollScope = PollScope.GUILD,
        publication_channel_id: int | None = None,
        role_weights: Sequence[RoleWeight] = (),
        multiple_choice: bool = False,
        winner_count: int = 1,
        description: str = "",
        starts: Instant | None = None,
        timezone: str | None = None,
        replace_schedule: int | None = None,
        now: Instant | None = None,
    ) -> int:
        """Validate and persist a poll with a deadline derived from its duration.

        Publication is separate, so creating a poll does not require a Discord message.
        A server poll belongs to the actor's guild. A network poll belongs to no guild
        and needs aliases usable in every guild.

        Only *role_weights* weigh the ballots: the guild's own settings are a starting point
        for whoever writes the poll, and are not applied here.
        """
        actor = self._actor.require_user()
        author_account_id = actor.require_account_id()
        if publication_channel_id is not None and actor.guild_id is None:
            raise AuthorizationError
        if scope is PollScope.GUILD and actor.guild_id != guild_id:
            raise AuthorizationError
        async with self._uow_factory() as uow:
            self._check_poll(question, duration_seconds)
            menu = menu.validated(VoteKind.GENERIC)
            if not 1 <= winner_count < len(menu.options) or (winner_count > 1 and not multiple_choice):
                msg = "A poll needs fewer winners than options, and only a multiple-choice poll can have several."
                raise InvalidVoteConfigurationError(msg, context={"winner_count": winner_count})
            if guild_id is not None and any(alias.guild_id not in (None, guild_id) for alias in menu.aliases):
                msg = "Poll options must belong to the poll guild."
                raise InvalidVoteConfigurationError(msg)
            if any((weight.guild_id, weight.kind) != (guild_id, VoteKind.GENERIC) for weight in role_weights):
                msg = "Poll role weights must belong to the poll guild."
                raise InvalidVoteConfigurationError(msg)
            if scope is PollScope.NETWORK:
                if guild_id is not None:
                    # No guild may weigh or manage a poll every guild votes in.
                    msg = "A network poll belongs to no guild."
                    raise InvalidVoteConfigurationError(msg)
                if any(alias.guild_id is not None for alias in menu.aliases):
                    # Guild-scoped aliases would leave the other guilds' cards unvotable.
                    msg = "Network poll options must not be scoped to one guild."
                    raise InvalidVoteConfigurationError(msg)
                await self._permissions.require(actor, VOTE_NETWORK_CREATE, uow=uow)
            await self._permissions.require(actor, VOTE_POLL_CREATE, uow=uow)
            if replace_schedule is not None:
                rows = await uow.votes.scheduled_polls(schedule_id=replace_schedule)
                if (
                    not rows
                    or rows[0].account_id != author_account_id
                    or rows[0].discord_id != actor.discord_user_id
                    or rows[0].guild_id != actor.guild_id
                    or rows[0].channel_id != publication_channel_id
                    or not await uow.votes.remove_schedule(replace_schedule)
                ):
                    raise InvalidVoteConfigurationError(
                        tr(t"poll-schedule-stale = This schedule has changed or already opened.")
                    )
            if starts is not None:
                if starts <= Instant.now():
                    raise InvalidVoteConfigurationError(tr(t"poll-start-past = Choose a start time in the future."))
                if actor.discord_user_id is None or actor.guild_id is None or publication_channel_id is None:
                    raise AuthorizationError
                settings = PollSettings(
                    question=question.strip(),
                    description=description.strip(),
                    duration_seconds=duration_seconds,
                    visibility=visibility,
                    menu=menu,
                    scope=scope,
                    role_weights=tuple(role_weights),
                    multiple_choice=multiple_choice,
                    winner_count=winner_count,
                )
                draft = ScheduledPoll(
                    0,
                    author_account_id,
                    actor.discord_user_id,
                    actor.guild_id,
                    publication_channel_id,
                    starts,
                    settings,
                )
                result = await uow.votes.schedule_poll(draft, timezone)
                await uow.commit()
                return result
            result = await uow.votes.create_generic_session(
                author_account_id=author_account_id,
                question=question.strip(),
                visibility=visibility,
                deadline=(now or Instant.now()).add(seconds=duration_seconds),
                menu=menu,
                guild_id=guild_id,
                scope=scope,
                publication_channel_id=publication_channel_id,
                publication_guild_id=actor.guild_id if publication_channel_id is not None else None,
                role_weights=role_weights,
                multiple_choice=multiple_choice,
                winner_count=winner_count,
                description=description.strip(),
            )
            await uow.commit()
            return result

    async def get_session(self, vote_session_id: int) -> VoteSessionSnapshot | None:
        async with self._uow_factory() as uow:
            return await uow.votes.get(vote_session_id)

    async def open_session_id_for_message(self, message_id: int) -> int | None:
        """Resolve a live card without loading ballots before taking the session lock."""
        async with self._uow_factory() as uow:
            return await uow.votes.open_session_id_for_message(message_id)

    async def get_session_for_message(self, message_id: int) -> VoteSessionSnapshot | None:
        """Return the session a Discord card displays, so the bot can turn a message into a session."""
        async with self._uow_factory() as uow:
            return await uow.votes.get_by_message(message_id)

    async def attach_message(self, vote_session_id: int, message_id: int) -> None:
        """Attach an observed presentation message to a session idempotently."""
        async with self._uow_factory() as uow:
            await uow.votes.attach_message(vote_session_id, message_id)
            await uow.commit()

    async def list_open(self, kind: VoteKind) -> Sequence[VoteSessionSnapshot]:
        async with self._uow_factory() as uow:
            return await uow.votes.list_open(kind)

    async def list_reviews(
        self,
        filters: ReviewFilters,
        *,
        sort: ReviewSort = ReviewSort.NEWEST,
        selector: PageSelector = FIRST_PAGE,
        page_size: int = 20,
    ) -> Page[VoteSessionSnapshot]:
        """Page build submission and edit votes for reviewers who can see unreviewed builds."""
        async with self._uow_factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_VIEW_PENDING, uow=uow)
            return await uow.votes.list_reviews(filters, sort=sort, selector=selector, page_size=page_size)

    async def list_network_polls(
        self,
        statuses: Collection[VoteStatus] = (),
        *,
        selector: PageSelector = FIRST_PAGE,
        page_size: int = 20,
    ) -> Page[VoteSessionSnapshot]:
        """Page the polls open to every server, newest first. No `statuses` means any.

        Anyone may read them. Server polls are left out, since their channel may be private.
        """
        async with self._uow_factory() as uow:
            return await uow.votes.list_network_polls(statuses, selector=selector, page_size=page_size)

    async def guild_polls(self, guild_id: int) -> Sequence[VoteSessionSnapshot]:
        """List the open and recently ended polls with a card in the actor's guild, open ones first.

        Cancelled polls are left out. A card's channel may be private, so show a poll only to
        someone who can see one of its cards.
        """
        if not isinstance(self._actor, UserActor) or self._actor.guild_id != guild_id:
            raise AuthorizationError
        async with self._uow_factory() as uow:
            return await uow.votes.guild_polls(
                guild_id, ended_since=Instant.now().subtract(hours=24 * RECENT_POLL_DAYS), limit=GUILD_POLL_LIMIT
            )

    async def cast_vote(
        self,
        vote_session_id: int,
        option_id: str,
        *,
        emoji: str | None = None,
        toggle: bool = True,
        count_revision: int | None = None,
    ) -> CastVoteResult:
        """Validate eligibility, weigh the ballot, and toggle one option on the actor's ballot.

        The option replaces the one selected before, or joins it in a multiple-choice poll.

        A ballot cast from Discord comes with `actor.guild_id`, which must be a guild the
        session is published in; that guild's aliases decide which emoji the option
        goes by. `emoji` picks one alias when the caller knows it, as a reaction does;
        otherwise the guild's first alias for the option is used. A ballot cast from
        the web has no guild and no alias.

        Selecting the same option again takes it off, even with another alias.
        Pass `toggle=False` to select instead: the option then stays selected, which makes
        repeating the call safe when the caller only knows the desired selection.
        The repository serializes the mutation and any threshold closure.
        """
        return await self._apply_ballot(
            self._actor.require_user(),
            vote_session_id,
            option_id,
            emoji=emoji,
            toggle=toggle,
            count_revision=count_revision,
        )

    async def _record_observed_reaction(
        self, voter: UserActor, vote_session_id: int, option_id: str, *, emoji: str, count_revision: int | None
    ) -> CastVoteResult:
        """Reconcile a verified card reaction while retaining the recount's executor."""
        return await self._apply_ballot(
            voter, vote_session_id, option_id, emoji=emoji, toggle=False, count_revision=count_revision
        )

    async def _apply_ballot(
        self,
        actor: UserActor,
        vote_session_id: int,
        option_id: str,
        *,
        emoji: str | None,
        toggle: bool,
        count_revision: int | None,
    ) -> CastVoteResult:
        snapshot = await self._ballot_session(actor, vote_session_id, count_revision)
        if isinstance(snapshot, CastVoteResult):
            return snapshot
        option = snapshot.menu.option(option_id)
        alias = None if actor.guild_id is None else snapshot.menu.alias_for(option_id, actor.guild_id, emoji=emoji)
        if option is None or (actor.guild_id is not None and alias is None):
            return CastVoteResult(session=snapshot, rejection=VoteRejection.INVALID_OPTION)

        return await self._write_ballot(
            actor,
            snapshot,
            lambda uow, weight: uow.votes.cast_vote(
                vote_session_id,
                Voter.of(actor),
                option,
                weight * option.multiplier,
                guild_id=actor.guild_id,
                emoji=None if alias is None else alias.emoji,
                toggle=toggle,
                count_revision=count_revision,
            ),
        )

    async def choose(self, vote_session_id: int, option_ids: Collection[str]) -> CastVoteResult:
        """Make the actor's ballot select exactly these options. No options withdraws it.

        Eligibility and weight work as in `cast_vote`. Repeating the call changes nothing.
        """
        if not option_ids:
            return await self.clear_vote(vote_session_id)
        actor = self._actor.require_user()
        snapshot = await self._ballot_session(actor, vote_session_id)
        if isinstance(snapshot, CastVoteResult):
            return snapshot
        chosen = set(option_ids)
        options = [option for option in snapshot.menu.options if option.id in chosen]
        aliases = (
            {}
            if actor.guild_id is None
            else {
                option.id: alias.emoji
                for option in options
                if (alias := snapshot.menu.alias_for(option.id, actor.guild_id)) is not None
            }
        )
        if (
            len(options) != len(chosen)
            or (len(options) > 1 and not snapshot.multiple_choice)
            or (actor.guild_id is not None and len(aliases) != len(options))
        ):
            return CastVoteResult(snapshot, VoteRejection.INVALID_OPTION)
        return await self._write_ballot(
            actor,
            snapshot,
            lambda uow, weight: uow.votes.choose(
                vote_session_id, Voter.of(actor), options, weight, guild_id=actor.guild_id, emojis=aliases
            ),
        )

    async def _write_ballot(
        self,
        actor: UserActor,
        snapshot: VoteSessionSnapshot,
        write: Callable[[VoteUnitOfWork, float], Awaitable[StoredVoteMutation | None]],
    ) -> CastVoteResult:
        """Run `write` with the actor's weight in the session, unless they may not vote."""
        member = await self._home_member(actor, snapshot, fresh=True)
        if isinstance(member, VoteRejection):
            return CastVoteResult(snapshot, member)
        async with self._uow_factory() as uow:
            weight = await self._weigh(uow, actor, snapshot, member)
            if isinstance(weight, VoteRejection):
                return CastVoteResult(snapshot, weight)
            mutation = await write(uow, weight)
            await uow.commit()
        return await self._ballot_result(snapshot.id, mutation)

    async def clear_vote(self, vote_session_id: int) -> CastVoteResult:
        """Remove the actor's ballot while the session is open, without toggling it back on."""
        return await self._amend_ballot(vote_session_id, lambda votes, voter: votes.clear_vote(vote_session_id, voter))

    async def give_reasons(self, vote_session_id: int, codes: Collection[str]) -> CastVoteResult:
        """Record why the actor denied an open build review. No codes takes the reasons back.

        Does nothing if the actor has no deny ballot.

        Raises:
            ValidationError: Voters cannot give one of these reasons.
        """
        chosen = [reason.code for reason in VOTER_REASONS if reason.code in codes]
        if len(chosen) != len(set(codes)):
            raise ValidationError(tr(t"reason-unavailable = That reason cannot be given here."))
        return await self._amend_ballot(
            vote_session_id, lambda votes, voter: votes.give_reasons(vote_session_id, voter, chosen)
        )

    async def _amend_ballot(
        self, vote_session_id: int, write: Callable[[VoteRepository, Voter], Awaitable[StoredVoteMutation | None]]
    ) -> CastVoteResult:
        """Run `write` on the ballot the actor already has, unless they may not vote."""
        actor = self._actor.require_user()
        snapshot = await self._ballot_session(actor, vote_session_id)
        if isinstance(snapshot, CastVoteResult):
            return snapshot
        member = await self._home_member(actor, snapshot, fresh=True)
        if isinstance(member, VoteRejection):
            return CastVoteResult(snapshot, member)
        async with self._uow_factory() as uow:
            if isinstance(rejection := await self._voter(uow, actor, snapshot, member), VoteRejection):
                return CastVoteResult(snapshot, rejection)
            mutation = await write(uow.votes, Voter.of(actor))
            await uow.commit()
        return await self._ballot_result(vote_session_id, mutation)

    async def _ballot_session(
        self, actor: UserActor, vote_session_id: int, count_revision: int | None = None
    ) -> VoteSessionSnapshot | CastVoteResult:
        snapshot = await self.get_session(vote_session_id)
        if snapshot is None:
            return CastVoteResult(session=None, rejection=VoteRejection.NOT_FOUND)
        if not snapshot.is_open and (count_revision is None or not snapshot.is_counting(count_revision)):
            return CastVoteResult(session=snapshot, rejection=VoteRejection.CLOSED)
        if actor.guild_id is not None and all(message.guild_id != actor.guild_id for message in snapshot.messages):
            return CastVoteResult(session=snapshot, rejection=VoteRejection.WRONG_GUILD)
        return snapshot

    async def _ballot_result(self, vote_session_id: int, mutation: StoredVoteMutation | None) -> CastVoteResult:
        if mutation is None:
            # The session closed or vanished between validation and the write.
            latest = await self.get_session(vote_session_id)
            rejection = VoteRejection.CLOSED if latest is not None else VoteRejection.NOT_FOUND
            return CastVoteResult(session=latest, rejection=rejection)
        return CastVoteResult(mutation.session, just_closed=mutation.just_closed)

    async def void_ballots(self, voter: Voter, guild_id: int) -> tuple[VoteSessionSnapshot, ...]:
        """Void a voter's ballots in the open sessions `guild_id` weighs, after it bans them.

        The voter need not have been a member: ballots from the web and other guilds count too.
        Ballots keep their weight when roles change, so a ban is the one membership
        change that removes them. Removing a ballot can still close a threshold vote.
        Returns the sessions that changed.
        """
        changed: list[VoteSessionSnapshot] = []
        for kind in VoteKind:
            for snapshot in await self.list_open(kind):
                if self._owner_guild_id(snapshot) != guild_id or not snapshot.selections_for(voter):
                    continue
                async with self._uow_factory() as uow:
                    mutation = await uow.votes.clear_vote(snapshot.id, voter, change=BallotChange.VOID)
                    await uow.commit()
                if mutation is not None:
                    changed.append(mutation.session)
        return tuple(changed)

    async def close(self, vote_session_id: int, *, recount: FinalRecount | None = None) -> CastVoteResult:
        """Count and close a generic poll if its author or an authorized actor requests it."""
        actor = self._actor.require_user()
        actor.require_account_id()
        snapshot = await self.get_session(vote_session_id)
        if snapshot is None:
            return CastVoteResult(None, VoteRejection.NOT_FOUND)
        if not snapshot.is_open:
            return CastVoteResult(snapshot, VoteRejection.CLOSED)
        return await self._count_and_close(snapshot, recount)

    async def edit_poll(
        self, snapshot: VoteSessionSnapshot, *, question: str, description: str, duration_seconds: int | None = None
    ) -> CastVoteResult:
        """Reword an open poll and, given a duration, close it that long from now.

        The choices stay as posted, because people have already voted for them. Rejects with
        `CLOSED` if the poll has changed since `snapshot`, like the other changes to a poll.
        """
        poll = snapshot.poll
        if poll is None:
            return CastVoteResult(snapshot, VoteRejection.CLOSED)
        self._check_poll(question, duration_seconds)
        question, description = question.strip(), description.strip()
        if (question, description) == (poll.question, poll.description) and duration_seconds is None:
            return CastVoteResult(snapshot)
        return await self._change_open_poll(
            snapshot,
            VoteStatus.OPEN,
            question=None if question == poll.question else question,
            description=None if description == poll.description else description,
            deadline=None if duration_seconds is None else Instant.now().add(seconds=duration_seconds),
        )

    async def cancel_poll(self, snapshot: VoteSessionSnapshot) -> CastVoteResult:
        """End an open poll without a result."""
        return await self._change_open_poll(snapshot, VoteStatus.VOID)

    async def _change_open_poll(
        self,
        snapshot: VoteSessionSnapshot,
        status: VoteStatus,
        *,
        question: str | None = None,
        description: str | None = None,
        deadline: Instant | None = None,
    ) -> CastVoteResult:
        """Move an open poll to `status` for its author or staff."""
        account = self._actor.require_user().require_account_id()
        if not snapshot.is_open:
            return CastVoteResult(snapshot, VoteRejection.CLOSED)
        async with self._uow_factory() as uow:
            rejection = await self._poll_authority(uow, snapshot, operation="close")
            if rejection is not None:
                return CastVoteResult(snapshot, rejection)
            updated = await uow.votes.transition_poll(
                snapshot, status, actor_id=account, question=question, description=description, deadline=deadline
            )
            await uow.commit()
        if updated is None:
            return CastVoteResult(snapshot, VoteRejection.CLOSED)
        return CastVoteResult(updated)

    @staticmethod
    def _check_poll(question: str, duration_seconds: int | None) -> None:
        if not question.strip():
            msg = "Poll question cannot be empty."
            raise InvalidVoteConfigurationError(msg)
        if duration_seconds is not None and not (
            MIN_POLL_DURATION_SECONDS <= duration_seconds <= MAX_POLL_DURATION_SECONDS
        ):
            msg = "Poll duration must be between 1 minute and 30 days."
            raise InvalidVoteConfigurationError(msg, context={"duration_seconds": duration_seconds})

    async def _poll_authority(
        self,
        uow: VoteUnitOfWork,
        snapshot: VoteSessionSnapshot,
        *,
        operation: Literal["close", "recount", "resolve"],
    ) -> VoteRejection | None:
        actor = self._actor
        current = await uow.votes.get(snapshot.id)
        if (
            current is None
            or current.poll is None
            or current.poll != snapshot.poll
            or current.status is not snapshot.status
        ):
            return VoteRejection.CLOSED
        permissions = await self._permissions.check(actor, *_POLL_STAFF_NODES, uow=uow)
        if not isinstance(actor, UserActor):
            return VoteRejection.NOT_AUTHORIZED
        actor = replace(actor, capabilities=permissions.allowed_nodes)
        if operation == "close":
            if (
                actor.account_id == current.author_account_id
                and actor.credential_scopes is not None
                and not permissions.allowed_nodes & {VOTE_POLL_CLOSE_ANY.name, VOTE_NETWORK_CLOSE_ANY.name}
                and not (await self._permissions.check(actor, VOTE_POLL_CREATE, uow=uow)).allowed
            ):
                return VoteRejection.NOT_AUTHORIZED
            return current.can_close(actor)
        return (
            None
            if current.can_review_poll(actor, recount_only=operation == "recount")
            else VoteRejection.NOT_AUTHORIZED
        )

    async def _count_and_close(self, snapshot: VoteSessionSnapshot, recount: FinalRecount | None) -> CastVoteResult:
        """Close a poll, first counting its reactions if it takes any. Button votes are stored as they are cast."""
        actor_id = None if isinstance(self._actor, WorkerActor) else self._actor.require_account_id()
        # A worker can reclaim an interrupted count after the lease. The revision fences
        # every ballot write and the final transition against a superseded attempt.
        async with self._uow_factory() as uow:
            if actor_id is not None:
                rejection = await self._poll_authority(
                    uow,
                    snapshot,
                    operation="recount" if snapshot.status is VoteStatus.REVIEW else "close",
                )
                if rejection is not None:
                    return CastVoteResult(snapshot, rejection)
            if not snapshot.uses_reactions:
                closed = await uow.votes.transition_poll(snapshot, VoteStatus.CLOSED, actor_id=actor_id)
                await uow.commit()
                if closed is None:
                    return CastVoteResult(snapshot, VoteRejection.CLOSED)
                return CastVoteResult(closed, just_closed=True)
            counting = await uow.votes.transition_poll(
                snapshot, VoteStatus.COUNTING, claim=True, retry_at=Instant.now().add(minutes=10), actor_id=actor_id
            )
            await uow.commit()
        if counting is None or counting.poll is None:
            return CastVoteResult(snapshot, VoteRejection.CLOSED)
        unreadable = tuple(sorted({*(card.id for card in counting.messages), *counting.poll.unreadable_cards}))
        failed = False
        try:
            with anyio.fail_after(8 * 60):
                if recount is not None:
                    _, unreadable = await recount(counting.id, counting.poll.count_revision)
                    # A card removed from the post registry between attempts is still missing.
                    detached = set(counting.poll.unreadable_cards).difference(card.id for card in counting.messages)
                    unreadable = tuple(sorted(detached.union(unreadable)))
        except Exception:
            logger.exception("Final count interrupted for poll %s", counting.id)
            failed = True
        status = VoteStatus.CLOSED
        retry_at = None
        if failed or unreadable:
            status = VoteStatus.REVIEW
            if counting.poll.count_attempts < 3 and snapshot.status is not VoteStatus.REVIEW:
                status = VoteStatus.COUNTING
                retry_at = Instant.now().add(minutes=1)
        async with self._uow_factory() as uow:
            result = await uow.votes.transition_poll(counting, status, unreadable=unreadable, retry_at=retry_at)
            await uow.commit()
        if result is None:
            return CastVoteResult(snapshot, VoteRejection.CLOSED)
        return CastVoteResult(result, just_closed=status is VoteStatus.CLOSED)

    async def close_due(
        self, now: Instant | None = None, *, recount: FinalRecount | None = None
    ) -> Sequence[VoteSessionSnapshot]:
        """Count due polls and resume interrupted counts after their retry time."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            due = await uow.votes.list_due(now or Instant.now())
        closed: list[VoteSessionSnapshot] = []
        for snapshot in due:
            result = await self._count_and_close(snapshot, recount)
            if result.just_closed and result.session is not None:
                closed.append(result.session)
        return closed

    async def pending_reviews(self, guild_id: int) -> Sequence[VoteSessionSnapshot]:
        """List polls with a card in this guild that staff must settle, oldest first.

        A server poll belongs to its own guild. Which decisions the caller may make on each
        one is for `VoteSessionSnapshot.can_review_poll` to say.
        """
        async with self._uow_factory() as uow:
            if not isinstance(self._actor, UserActor) or self._actor.guild_id != guild_id:
                raise AuthorizationError
            await self._permissions.require(self._actor, *_POLL_STAFF_NODES, mode="any", uow=uow)
            return await uow.votes.pending_reviews(guild_id)

    async def retry_poll_count(self, snapshot: VoteSessionSnapshot, *, recount: FinalRecount) -> CastVoteResult:
        """Read the cards again for the exact revision the reviewer inspected."""
        self._actor.require_user()
        if snapshot.poll is None or snapshot.status is not VoteStatus.REVIEW:
            return CastVoteResult(snapshot, VoteRejection.CLOSED)
        return await self._count_and_close(snapshot, recount)

    async def finalize_poll(self, snapshot: VoteSessionSnapshot, *, reason: str) -> CastVoteResult:
        """Seal the reviewed poll using the ballots already collected."""
        return await self._resolve_poll_review(snapshot, VoteStatus.CLOSED, reason=reason)

    async def void_poll(self, snapshot: VoteSessionSnapshot, *, reason: str) -> CastVoteResult:
        """Discard the reviewed poll's result."""
        return await self._resolve_poll_review(snapshot, VoteStatus.VOID, reason=reason)

    async def reopen_poll(self, snapshot: VoteSessionSnapshot, *, reason: str, deadline: Instant) -> CastVoteResult:
        """Resume voting on the reviewed poll until the new deadline."""
        return await self._resolve_poll_review(snapshot, VoteStatus.OPEN, reason=reason, deadline=deadline)

    async def _resolve_poll_review(
        self,
        snapshot: VoteSessionSnapshot,
        status: VoteStatus,
        *,
        reason: str,
        deadline: Instant | None = None,
    ) -> CastVoteResult:
        actor = self._actor.require_user()
        if snapshot.poll is None or snapshot.status is not VoteStatus.REVIEW:
            return CastVoteResult(snapshot, VoteRejection.CLOSED)
        account = actor.require_account_id()
        if not reason.strip():
            msg = "Give a reason for this review decision."
            raise InvalidVoteConfigurationError(msg)
        if status is VoteStatus.OPEN and (deadline is None or deadline <= Instant.now()):
            msg = "Choose a future voting deadline."
            raise InvalidVoteConfigurationError(msg)
        async with self._uow_factory() as uow:
            rejection = await self._poll_authority(uow, snapshot, operation="resolve")
            if rejection is not None:
                return CastVoteResult(snapshot, rejection)
            updated = await uow.votes.transition_poll(
                snapshot,
                status,
                actor_id=account,
                deadline=deadline,
                reason=reason,
                unreadable=snapshot.poll.unreadable_cards if status is not VoteStatus.OPEN else (),
            )
            await uow.commit()
        if updated is None:
            return CastVoteResult(snapshot, VoteRejection.CLOSED)
        return CastVoteResult(updated, just_closed=status is VoteStatus.CLOSED)

    async def configuration(self, guild_id: int, kind: VoteKind) -> VoteConfiguration:
        """Read a consistent snapshot of stored configuration, without applying defaults."""
        async with self._uow_factory() as uow:
            await uow.votes.lock_configuration(guild_id)
            result = VoteConfiguration(
                await uow.votes.get_emoji_preset(guild_id, kind),
                tuple(sorted(await uow.votes.list_role_weights(guild_id, kind), key=lambda weight: weight.role_id)),
            )
            await uow.commit()
            return result

    async def emoji_preset(self, guild_id: int, kind: VoteKind) -> EmojiPreset:
        return (await self.emoji_presets((guild_id,), kind))[guild_id]

    async def emoji_presets(self, guild_ids: Sequence[int], kind: VoteKind) -> dict[int, EmojiPreset]:
        """Read one preset snapshot for distinct guilds, applying defaults where unset."""
        guilds = tuple(sorted(set(guild_ids)))
        if not guilds:
            return {}
        async with self._uow_factory() as uow:
            presets = await uow.votes.get_emoji_presets(guilds, kind)
        return {guild_id: presets.get(guild_id) or self._default_emoji_preset(guild_id, kind) for guild_id in guilds}

    @staticmethod
    def _default_emoji_preset(guild_id: int, kind: VoteKind) -> EmojiPreset:
        if kind is VoteKind.GENERIC:
            menu = VoteMenu(
                tuple(
                    VoteOption(str(index), VoteChoice.GENERIC, label=f"Option {index}", position=index - 1)
                    for index in range(1, len(DEFAULT_GENERIC_EMOJIS) + 1)
                ),
                tuple(
                    VoteAlias(str(index), emoji, guild_id, index - 1)
                    for index, emoji in enumerate(DEFAULT_GENERIC_EMOJIS, 1)
                ),
            )
        else:
            menu = replace(
                DEFAULT_VOTE_MENU,
                aliases=tuple(replace(alias, guild_id=guild_id) for alias in DEFAULT_VOTE_MENU.aliases),
            )
        return EmojiPreset(guild_id, kind, menu)

    async def list_role_weights(self, guild_id: int, kind: VoteKind) -> Sequence[RoleWeight]:
        async with self._uow_factory() as uow:
            return await uow.votes.list_role_weights(guild_id, kind)
