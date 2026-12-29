from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from unittest.mock import AsyncMock, Mock

import pytest
from whenever import Instant

from squid.core.actors import ActingContext, UserActor, WorkerActor
from squid.core.pagination import Page, PageSelector, offset_page
from squid.core.permissions.domain.catalogue import VOTE_LOG_DELETE_CAST
from squid.core.permissions.models import PermissionGrant
from squid.core.voting.application import VoteService
from squid.core.voting.domain import (
    DEFAULT_VOTE_MENU,
    BallotChange,
    BuildEditVoteTarget,
    DeleteLogVoteTarget,
    EmojiPreset,
    GuildMember,
    PollScope,
    ReviewFilters,
    ReviewSort,
    RoleWeight,
    StoredVoteMutation,
    Thresholds,
    VoteChange,
    VoteKind,
    VoteMenu,
    VoteMessage,
    VoteOption,
    Voter,
    VoteRejection,
    VoteSelection,
    VoteSessionResult,
    VoteSessionSnapshot,
    VoteStatus,
    VoteVisibility,
)
from squid.core.voting.domain.models import VoteConfiguration
from tests.support.voting import (
    DEFAULT_BUILD_TARGET,
    VoteUnitOfWork,
    build_snapshot,
    generic_menu,
    poll_snapshot,
)

DELETE_LOG = frozenset({VOTE_LOG_DELETE_CAST.name})
OWNER_GUILD_ID = 10
"""The guild that owns the default snapshot, matching its message location."""

VOTING_GUILD_ID = 999
"""A guild that hosts a card for a shared session without owning it."""


@dataclass(frozen=True)
class CastVoteCall:
    vote_session_id: int
    account_id: int | None
    guild_id: int | None
    option_id: str
    emoji: str | None
    desired_weight: float


def snapshot(
    *,
    kind: VoteKind = VoteKind.BUILD,
    status: VoteStatus = VoteStatus.OPEN,
    result: VoteSessionResult = VoteSessionResult.PENDING,
    votes: dict[int, float] | None = None,
) -> VoteSessionSnapshot:
    # A delete-log session is owned by the server holding the message it targets,
    # which is also where its card lives.
    target = (
        DeleteLogVoteTarget(message_id=501, channel_id=200, server_id=OWNER_GUILD_ID)
        if kind is VoteKind.DELETE_LOG
        else DEFAULT_BUILD_TARGET
    )
    return build_snapshot(kind=kind, status=status, result=result, votes=votes, target=target)


def shared_snapshot() -> VoteSessionSnapshot:
    """A build review with cards in both the owner guild and another guild."""
    return replace(
        snapshot(),
        messages=(VoteMessage(100, 200, OWNER_GUILD_ID), VoteMessage(101, 201, VOTING_GUILD_ID)),
    )


class FakeVoteRepository:
    async def lock_configuration(self, guild_id: int) -> None:
        pass

    """Record service calls and return configured snapshots and mutations without applying votes."""

    def __init__(self, session: VoteSessionSnapshot | None):
        self.session = session
        self.cast_calls: list[CastVoteCall] = []
        self.clear_calls: list[tuple[int, Voter, BallotChange]] = []
        self.mutation: StoredVoteMutation | None = None
        self.role_weights: dict[tuple[int, VoteKind], list[RoleWeight]] = {}
        self.role_weight_lookups: list[tuple[int, VoteKind]] = []
        self.due: list[VoteSessionSnapshot] = []
        self.generic_scopes: list[PollScope] = []
        self.build_create_calls: list[tuple[int, Thresholds, int, list[VoteChange], VoteMenu]] = []
        self.delete_create_calls: list[tuple[int, Thresholds, int, int, int, VoteMenu]] = []
        self.generic_create_calls: list[tuple[int, str, VoteVisibility, Instant, int | None]] = []
        self.attach_calls: list[tuple[int, int]] = []
        self.maintainers: frozenset[int] = frozenset()

    async def list_build_maintainers(self, build_id: int) -> frozenset[int]:
        return self.maintainers

    async def get_or_create_build_submission_session(
        self,
        *,
        author_account_id: int,
        thresholds: Thresholds,
        staff_review_at: Instant,
        build_id: int,
        changes: Sequence[VoteChange],
        menu: VoteMenu,
    ) -> int:
        self.build_create_calls.append((author_account_id, thresholds, build_id, list(changes), menu))
        return 23

    async def create_generic_session(
        self,
        *,
        author_account_id: int,
        question: str,
        visibility: VoteVisibility,
        deadline: Instant,
        menu: VoteMenu,
        guild_id: int | None = None,
        scope: PollScope = PollScope.GUILD,
        publication_channel_id: int | None = None,
        publication_guild_id: int | None = None,
        role_weights: Sequence[RoleWeight] = (),
        multiple_choice: bool = False,
    ) -> int:
        self.generic_create_calls.append((author_account_id, question, visibility, deadline, guild_id))
        self.generic_scopes.append(scope)
        return 26

    async def attach_message(self, vote_session_id: int, message_id: int) -> None:
        # Replace the list so the fake UOW only publishes the attachment on commit.
        self.attach_calls = [*self.attach_calls, (vote_session_id, message_id)]

    async def create_delete_log_session(
        self,
        *,
        author_account_id: int,
        thresholds: Thresholds,
        message_id: int,
        channel_id: int,
        server_id: int,
        menu: VoteMenu,
    ) -> int:
        self.delete_create_calls.append((author_account_id, thresholds, message_id, channel_id, server_id, menu))
        return 25

    async def open_session_id_for_message(self, message_id: int) -> int | None:
        return self.session.id if self.session and self.session.is_open else None

    async def get_by_message(self, message_id: int) -> VoteSessionSnapshot | None:
        return self.session

    async def get(self, vote_session_id: int) -> VoteSessionSnapshot | None:
        return self.session

    async def list_open(self, kind: VoteKind) -> Sequence[VoteSessionSnapshot]:
        return [] if self.session is None or self.session.kind is not kind else [self.session]

    async def list_reviews(
        self, filters: ReviewFilters, *, sort: ReviewSort, selector: PageSelector, page_size: int
    ) -> Page[VoteSessionSnapshot]:
        session = self.session
        visible = (
            session is not None
            and session.kind in filters.vote_kinds
            and (not filters.statuses or session.status in filters.statuses)
        )
        return offset_page([session] if visible and session else [], offset=selector.offset, page_size=page_size)

    async def list_network_polls(
        self, statuses: Collection[VoteStatus], *, selector: PageSelector, page_size: int
    ) -> Page[VoteSessionSnapshot]:
        raise NotImplementedError

    async def cast_vote(
        self,
        vote_session_id: int,
        voter: Voter,
        option: VoteOption,
        weight: float,
        *,
        guild_id: int | None = None,
        emoji: str | None = None,
        toggle: bool = True,
        count_revision: int | None = None,
    ) -> StoredVoteMutation | None:
        self.cast_calls.append(
            CastVoteCall(
                vote_session_id=vote_session_id,
                account_id=voter.account_id,
                guild_id=guild_id,
                option_id=option.id,
                emoji=emoji,
                desired_weight=weight,
            )
        )
        return self.mutation

    async def choose(
        self,
        vote_session_id: int,
        voter: Voter,
        options: Sequence[VoteOption],
        weight: float,
        *,
        guild_id: int | None = None,
        emojis: Mapping[str, str] = {},
    ) -> StoredVoteMutation | None:
        for option in options:
            await self.cast_vote(
                vote_session_id, voter, option, weight, guild_id=guild_id, emoji=emojis.get(option.id), toggle=False
            )
        return self.mutation

    async def clear_vote(
        self, vote_session_id: int, voter: Voter, *, change: BallotChange = BallotChange.CLEAR
    ) -> StoredVoteMutation | None:
        self.clear_calls.append((vote_session_id, voter, change))
        return self.mutation

    async def close(self, vote_session_id: int) -> StoredVoteMutation | None:
        return self.mutation

    async def transition_poll(
        self,
        snapshot: VoteSessionSnapshot,
        status: VoteStatus,
        *,
        retry_at: Instant | None = None,
        unreadable: Sequence[int] = (),
        deadline: Instant | None = None,
        question: str | None = None,
        actor_id: int | None = None,
        reason: str = "",
        claim: bool = False,
    ) -> VoteSessionSnapshot | None:
        if self.session != snapshot or snapshot.poll is None:
            return None
        poll = snapshot.poll
        self.session = replace(
            snapshot,
            status=status,
            poll=replace(
                poll,
                count_revision=poll.count_revision + 1,
                count_attempts=poll.count_attempts + int(claim),
                unreadable_cards=tuple(unreadable),
                retry_at=retry_at,
            ),
        )
        return self.session

    async def guild_polls(self, guild_id: int, *, ended_since: Instant, limit: int) -> Sequence[VoteSessionSnapshot]:
        return []

    async def pending_reviews(self, guild_id: int) -> Sequence[VoteSessionSnapshot]:
        return []

    async def list_due(self, now: Instant) -> Sequence[VoteSessionSnapshot]:
        return self.due

    async def configurations(self, guild_id: int) -> dict[VoteKind, VoteConfiguration]:
        return {kind: VoteConfiguration(None, tuple(self.role_weights.get((guild_id, kind), ()))) for kind in VoteKind}

    async def get_emoji_presets(self, guild_ids: Sequence[int], kind: VoteKind) -> dict[int, EmojiPreset]:
        return {}

    async def get_emoji_preset(self, guild_id: int, kind: VoteKind) -> EmojiPreset | None:
        return None

    async def set_emoji_preset(self, preset: EmojiPreset) -> None:
        pass

    async def list_role_weights(self, guild_id: int, kind: VoteKind) -> Sequence[RoleWeight]:
        self.role_weight_lookups.append((guild_id, kind))
        return self.role_weights.get((guild_id, kind), [])

    async def set_role_weight(self, weight: RoleWeight) -> None:
        pass

    async def reset_configuration(self, guild_id: int, kind: VoteKind | None = None) -> None:
        pass


def vote_grants(*nodes: str, account_id: int = 7) -> tuple[PermissionGrant, ...]:
    return tuple(PermissionGrant(pattern=node, effect=1, subject_account_id=account_id) for node in nodes)


@pytest.mark.parametrize("scoped_out", [True, False])
async def test_limited_credentials_and_a_revoked_cast_grant_cannot_change_ballots(scoped_out: bool) -> None:
    initial = snapshot()
    repository = FakeVoteRepository(initial)
    grants = () if scoped_out else (PermissionGrant(pattern="vote.build.cast", effect=-1, subject_account_id=7),)
    service = partial(VoteService, uow_factory=lambda: VoteUnitOfWork(repository, grants=grants))
    context = ActingContext.direct(
        UserActor(
            account_id=7,
            guild_id=OWNER_GUILD_ID,
            credential_scopes=frozenset({"vote.poll.create"}) if scoped_out else None,
            capabilities=frozenset({"vote.build.cast"}),
        )
    )
    cast = await service(actor=context.effective).cast_vote(initial.id, "approve")
    cleared = await service(actor=context.effective).clear_vote(initial.id)
    assert cast.rejection is VoteRejection.NOT_ELIGIBLE
    assert cleared.rejection is VoteRejection.NOT_ELIGIBLE
    assert repository.cast_calls == []


@pytest.mark.parametrize(
    ("kind", "grant", "guild_id", "accepted"),
    [
        # Each kind of vote has its own permission.
        (VoteKind.BUILD, PermissionGrant(pattern="vote.poll.cast", effect=-1, subject_account_id=7), None, True),
        (VoteKind.DELETE_LOG, None, OWNER_GUILD_ID, False),
        (
            VoteKind.DELETE_LOG,
            PermissionGrant(pattern="vote.log_delete.cast", effect=1, subject_account_id=7),
            OWNER_GUILD_ID,
            True,
        ),
        # A deny in the owner guild reaches a web ballot, which comes from no guild.
        (
            VoteKind.BUILD,
            PermissionGrant(pattern="vote.build.cast", effect=-1, subject_account_id=7, scope_guild_id=OWNER_GUILD_ID),
            None,
            False,
        ),
    ],
)
async def test_each_kind_of_vote_checks_its_own_permission_in_the_weighing_guild(
    kind: VoteKind, grant: PermissionGrant | None, guild_id: int | None, accepted: bool
) -> None:
    initial = snapshot(kind=kind)
    repository = FakeVoteRepository(initial)
    repository.mutation = StoredVoteMutation(initial)
    service = VoteService(
        build_owner_guild_id=OWNER_GUILD_ID,
        uow_factory=lambda: VoteUnitOfWork(repository, grants=() if grant is None else (grant,)),
        actor=UserActor(account_id=7, discord_user_id=70 if guild_id else None, guild_id=guild_id),
    )

    result = await service.cast_vote(12, "approve")

    assert result.rejection is (None if accepted else VoteRejection.NOT_ELIGIBLE)


async def test_initial_build_vote_creation_uses_idempotent_repository_operation() -> None:
    repository = FakeVoteRepository(None)
    service = VoteService(
        uow_factory=lambda: VoteUnitOfWork(repository), actor=WorkerActor(worker_name="submission-review")
    )
    changes: list[VoteChange] = [("submission_status", 0, 1)]

    session_id = await service.ensure_build_submission_vote(
        author_account_id=7, thresholds=Thresholds(3, -3), staff_review_at=Instant.now(), build_id=42, changes=changes
    )

    assert session_id == 23
    assert repository.build_create_calls == [(7, Thresholds(3, -3), 42, changes, DEFAULT_VOTE_MENU)]


@pytest.mark.parametrize("emoji", ["👍", "👎"])
async def test_cast_vote_applies_choice(emoji: str) -> None:
    initial = snapshot()
    repository = FakeVoteRepository(initial)
    repository.mutation = StoredVoteMutation(initial)
    service = VoteService(
        build_owner_guild_id=OWNER_GUILD_ID,
        uow_factory=lambda: VoteUnitOfWork(repository),
        actor=UserActor(account_id=7, discord_user_id=70, guild_id=OWNER_GUILD_ID),
    )
    option_id = "approve" if emoji == "👍" else "deny"

    result = await service.cast_vote(12, option_id, emoji=emoji)

    assert result.accepted
    assert repository.cast_calls == [
        CastVoteCall(
            vote_session_id=12,
            account_id=7,
            guild_id=10,
            option_id=option_id,
            emoji=emoji,
            desired_weight=1.0,
        )
    ]


@pytest.mark.parametrize(
    ("kind", "author", "maintainers", "rejected"),
    [
        (VoteKind.BUILD, 7, frozenset(), True),
        (VoteKind.BUILD, 1, frozenset({7}), True),
        (VoteKind.BUILD_EDIT, 7, frozenset(), True),
        # A creator may still weigh in on someone else's edit to their build.
        (VoteKind.BUILD_EDIT, 1, frozenset({7}), False),
    ],
)
async def test_a_review_refuses_votes_on_your_own_proposal(
    kind: VoteKind, author: int, maintainers: frozenset[int], rejected: bool
) -> None:
    target = BuildEditVoteTarget(42, 1, {}, ()) if kind is VoteKind.BUILD_EDIT else DEFAULT_BUILD_TARGET
    initial = build_snapshot(kind=kind, author_account_id=author, target=target)
    repository = FakeVoteRepository(initial)
    repository.maintainers = maintainers
    repository.mutation = StoredVoteMutation(initial)
    service = VoteService(
        build_owner_guild_id=OWNER_GUILD_ID,
        uow_factory=lambda: VoteUnitOfWork(repository),
        actor=UserActor(account_id=7),
    )

    result = await service.cast_vote(12, "approve")

    assert result.rejection is (VoteRejection.OWN_REVIEW if rejected else None)


async def test_cast_vote_rejects_a_guild_the_session_is_not_published_in() -> None:
    repository = FakeVoteRepository(snapshot())
    service = VoteService(
        uow_factory=lambda: VoteUnitOfWork(repository),
        actor=UserActor(account_id=7, discord_user_id=70, guild_id=999),
    )

    result = await service.cast_vote(12, "approve")

    assert result.rejection is VoteRejection.WRONG_GUILD
    assert repository.cast_calls == []


async def test_closed_vote_is_rejected_before_mutation() -> None:
    repository = FakeVoteRepository(snapshot(status=VoteStatus.CLOSED, result=VoteSessionResult.APPROVED))
    service = VoteService(
        uow_factory=lambda: VoteUnitOfWork(repository),
        actor=UserActor(account_id=7, discord_user_id=70, capabilities=DELETE_LOG, guild_id=OWNER_GUILD_ID),
    )

    result = await service.cast_vote(12, "approve", emoji="👍")

    assert result.rejection is VoteRejection.CLOSED
    assert repository.cast_calls == []


async def test_race_with_another_closing_vote_returns_closed_rejection() -> None:
    """Simulate closure between the initial read and mutation, then check the service's response."""
    initial = snapshot()
    repository = FakeVoteRepository(initial)
    repository.mutation = None
    repository.session = initial
    service = VoteService(
        uow_factory=lambda: VoteUnitOfWork(repository),
        actor=UserActor(account_id=7, discord_user_id=70, guild_id=OWNER_GUILD_ID),
    )

    async def get_after_mutation(vote_session_id: int) -> VoteSessionSnapshot:
        if repository.cast_calls:
            return replace(initial, status=VoteStatus.CLOSED, result=VoteSessionResult.DENIED)
        return initial

    repository.get = get_after_mutation  # type: ignore[method-assign]
    result = await service.cast_vote(12, "deny", emoji="👎")

    assert result.rejection is VoteRejection.CLOSED
    assert not result.just_closed


async def test_poll_creation_needs_no_guild_and_no_publication_target() -> None:
    """A poll is a database row before it is a Discord message."""
    repository = FakeVoteRepository(None)
    service = VoteService(
        uow_factory=lambda: VoteUnitOfWork(repository, grants=vote_grants("vote.poll.create")),
        actor=UserActor(account_id=7),
    )
    session_id = await service.create_generic_poll(
        question="  Which one?  ",
        visibility=VoteVisibility.ANONYMOUS_LIVE,
        duration_seconds=3600,
        menu=generic_menu(None),
    )

    assert session_id == 26
    author, question, visibility, _deadline, guild_id = repository.generic_create_calls[0]
    assert (author, question, visibility, guild_id) == (7, "Which one?", VoteVisibility.ANONYMOUS_LIVE, None)


async def test_closing_a_poll_requires_the_creator_or_the_close_any_capability() -> None:
    poll = poll_snapshot(id=12, author_account_id=7, guild_id=10, messages=(VoteMessage(100, 200, 10),))
    repository = FakeVoteRepository(poll)
    repository.mutation = StoredVoteMutation(
        session=replace(poll, status=VoteStatus.CLOSED, result=VoteSessionResult.CANCELLED),
        just_closed=True,
    )
    service = partial(VoteService, uow_factory=lambda: VoteUnitOfWork(repository))

    stranger = await service(actor=UserActor(account_id=8, discord_user_id=80, guild_id=10)).close(12)

    async def recount(session: int, revision: int) -> tuple[bool, tuple[int, ...]]:
        return False, ()

    creator = await service(actor=UserActor(account_id=7, discord_user_id=70, guild_id=10)).close(12, recount=recount)

    assert stranger.rejection is VoteRejection.NOT_AUTHORIZED
    assert creator.accepted
    assert creator.just_closed


async def test_a_web_ballot_selects_the_option_and_weighs_the_voters_current_roles() -> None:
    initial = snapshot()
    repository = FakeVoteRepository(initial)
    repository.role_weights = {(OWNER_GUILD_ID, VoteKind.BUILD): [RoleWeight(OWNER_GUILD_ID, VoteKind.BUILD, 5, 3.0)]}
    members = Mock(voter_member=AsyncMock(return_value=GuildMember(70, frozenset({5}))))
    repository.mutation = StoredVoteMutation(initial)
    service = VoteService(
        build_owner_guild_id=OWNER_GUILD_ID,
        uow_factory=lambda: VoteUnitOfWork(repository),
        members=members,
        actor=UserActor(account_id=7),
    )

    result = await service.choose(12, ["deny"])

    assert result.accepted
    # Only a multiple-choice poll takes several.
    assert (await service.choose(12, ["approve", "deny"])).rejection is VoteRejection.INVALID_OPTION
    assert repository.cast_calls == [CastVoteCall(12, 7, None, "deny", None, 3.0)]
    members.voter_member.assert_awaited_once_with(OWNER_GUILD_ID, Voter.account(7), fresh=True)


@pytest.mark.parametrize("actor", [UserActor(account_id=7), UserActor(discord_user_id=70, guild_id=VOTING_GUILD_ID)])
@pytest.mark.parametrize("ban", [VoteRejection.BANNED, None])
async def test_someone_outside_the_owner_guild_votes_unless_it_bans_them(
    actor: UserActor, ban: VoteRejection | None
) -> None:
    initial = shared_snapshot()
    repository = FakeVoteRepository(initial)
    repository.mutation = StoredVoteMutation(initial)
    service = VoteService(
        build_owner_guild_id=OWNER_GUILD_ID,
        uow_factory=lambda: VoteUnitOfWork(repository),
        members=Mock(voter_member=AsyncMock(return_value=ban)),
        actor=actor,
    )

    assert (await service.cast_vote(12, "approve")).rejection is ban
    assert await service.base_weight(12) == (ban or 1.0)
    assert [call.desired_weight for call in repository.cast_calls] == ([] if ban else [1.0])


@pytest.mark.parametrize(("guild_id", "voided"), [(OWNER_GUILD_ID, True), (VOTING_GUILD_ID, False)])
async def test_a_ban_voids_ballots_only_in_the_sessions_that_guild_weighs(guild_id: int, voided: bool) -> None:
    selections = (
        VoteSelection(voter=Voter.account(7), guild_id=VOTING_GUILD_ID, option_id="approve", emoji="👍", weight=4.0),
    )
    initial = replace(shared_snapshot(), selections=selections, votes={Voter.account(7): 4.0})
    repository = FakeVoteRepository(initial)
    repository.mutation = StoredVoteMutation(replace(initial, selections=(), votes={}))
    service = VoteService(
        build_owner_guild_id=OWNER_GUILD_ID,
        uow_factory=lambda: VoteUnitOfWork(repository),
        actor=WorkerActor(worker_name="discord.ban"),
    )

    changed = await service.void_ballots(Voter.account(7), guild_id)

    assert repository.clear_calls == ([(12, Voter.account(7), BallotChange.VOID)] if voided else [])
    assert [session.id for session in changed] == ([12] if voided else [])


@pytest.mark.parametrize(
    ("capabilities", "author", "rejection"),
    [
        (frozenset(), True, None),
        (frozenset(), False, VoteRejection.NOT_AUTHORIZED),
        (frozenset({"vote.poll.close_any"}), False, VoteRejection.NOT_AUTHORIZED),
        (frozenset({"vote.network.close_any"}), False, None),
    ],
)
def test_only_the_author_or_network_staff_close_a_network_poll(
    capabilities: frozenset[str], author: bool, rejection: VoteRejection | None
) -> None:
    poll = poll_snapshot(author_account_id=2, guild_id=None, scope=PollScope.NETWORK, menu=generic_menu(None))
    actor = UserActor(account_id=2 if author else 3, guild_id=999, capabilities=capabilities)

    assert poll.can_close(actor) is rejection
    assert poll.can_review_poll(actor, recount_only=False) is ("vote.network.close_any" in capabilities)


@pytest.mark.parametrize("recount_fails", [False, True])
async def test_a_due_poll_is_recounted_before_it_closes_only_if_the_recount_succeeds(recount_fails: bool) -> None:
    selections = (VoteSelection(voter=Voter.account(7), guild_id=77, option_id="one", emoji="1️⃣", weight=9.0),)
    poll = replace(poll_snapshot(guild_id=77, visibility=VoteVisibility.VISIBLE_LIVE), selections=selections)
    repository = FakeVoteRepository(poll)
    repository.due = [poll]
    service = VoteService(uow_factory=lambda: VoteUnitOfWork(repository), actor=WorkerActor(worker_name="test-worker"))
    recounted: list[int] = []

    async def recount(vote_session_id: int, revision: int) -> tuple[bool, tuple[int, ...]]:
        recounted.append(vote_session_id)
        if recount_fails:
            raise RuntimeError("Discord is down")
        return False, ()

    await service.close_due(recount=recount)

    assert recounted == [poll.id]
    assert repository.session is not None
    assert repository.session.status is (VoteStatus.COUNTING if recount_fails else VoteStatus.CLOSED)


async def test_failed_final_counts_pause_for_review_and_finalize_uses_collected_ballots() -> None:
    poll = poll_snapshot(visibility=VoteVisibility.VISIBLE_LIVE, messages=(VoteMessage(100, 200, 10),))
    repository = FakeVoteRepository(poll)
    service = partial(
        VoteService,
        uow_factory=lambda: VoteUnitOfWork(
            repository, grants=(*vote_grants("vote.poll.close_any"), *vote_grants("vote.poll.recount", account_id=8))
        ),
    )
    attempts: list[int] = []

    async def recount(session_id: int, revision: int) -> tuple[bool, tuple[int, ...]]:
        attempts.append(revision)
        return False, (100,)

    for _ in range(3):
        assert repository.session is not None
        repository.due = [repository.session]
        assert not await service(actor=WorkerActor(worker_name="test-worker")).close_due(recount=recount)

    review = repository.session
    assert review
    assert review.poll
    assert review.status is VoteStatus.REVIEW
    assert review.poll.unreadable_cards == (100,)
    manager = UserActor(account_id=7, discord_user_id=70, guild_id=10, capabilities=frozenset({"vote.poll.close_any"}))
    recount_staff = replace(manager, account_id=8, capabilities=frozenset({"vote.poll.recount"}))
    refused = await service(actor=recount_staff).finalize_poll(review, reason="Accept collected ballots")
    assert refused.rejection is VoteRejection.NOT_AUTHORIZED
    result = await service(actor=manager).finalize_poll(review, reason="Card deleted")
    assert result.just_closed
    assert result.session
    assert result.session.status is VoteStatus.CLOSED
    assert len(set(attempts)) == 3
    stale = await service(actor=manager).void_poll(review, reason="Old preview")
    assert stale.rejection is VoteRejection.CLOSED
