import asyncio
from collections.abc import AsyncGenerator, Sequence
from functools import partial

import pytest
from alembic_utils.pg_function import PGFunction
from alembic_utils.pg_trigger import PGTrigger
from anyio import create_task_group
from sqlalchemy import Table, insert, select, text, update
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account, AccountIdentity, AccountProfile
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build, BuildCredit
from squid.core.errors import DataIntegrityError
from squid.core.messages.models import Message
from squid.core.pagination import FIRST_PAGE
from squid.core.persistence.alembic_entities import current_entities
from squid.core.persistence.base import Base
from squid.core.posts.models import DiscordPost
from squid.core.settings.models import ServerSetting
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.voting.domain import (
    ReviewFilters,
    ReviewSort,
    RoleWeight,
    StoredVoteMutation,
    Thresholds,
    VoteKind,
    VoteMenu,
    VoteOption,
    Voter,
    VoteSessionResult,
    VoteSessionSnapshot,
    VoteStatus,
    VoteVisibility,
)
from squid.core.voting.models import (
    BuildVoteSession,
    DeleteLogVoteSession,
    GenericVoteRoleWeight,
    GenericVoteSession,
    Vote,
    VoteBallotEvent,
    VoteSession,
    VoteSessionOption,
    VoteSessionOptionAlias,
)
from tests.support.database import TEST_WORKER
from tests.support.schema import model_tables, with_foreign_key_targets
from tests.support.unit_of_work import transact
from tests.support.voting import (
    AUTHOR_ACCOUNT_IDS,
    BUILD_ID,
    GUILD_ID,
    VOTER_ACCOUNT_IDS,
    attach_vote_message,
    generic_menu,
    record_vote_message,
    seed_delete_log_vote,
)

_TABLES: tuple[Table, ...] = with_foreign_key_targets(
    *model_tables(
        VoteSession,
        VoteSessionOption,
        VoteSessionOptionAlias,
        VoteBallotEvent,
        AccountIdentity,
        BuildVoteSession,
        BuildSubmission,
        DeleteLogVoteSession,
        GenericVoteRoleWeight,
        GenericVoteSession,
        Vote,
        Message,
        DiscordPost,
        AccountProfile,
        # Voters without a display name are named after their credits.
        BuildCredit,
    )
)

_KIND_SUBTYPE_ENTITIES = {
    "enforce_vote_session_kind_subtype",
    "vote_sessions_kind_subtype_check",
    "build_vote_sessions_kind_subtype_check",
    "delete_log_vote_sessions_kind_subtype_check",
    "generic_vote_sessions_kind_subtype_check",
}


def _kind_subtype_sql() -> list[str]:
    statements = [
        entity.to_sql_statement_create().text
        for entity in current_entities()
        if isinstance(entity, PGFunction | PGTrigger) and entity.signature.partition("(")[0] in _KIND_SUBTYPE_ENTITIES
    ]
    assert len(statements) == len(_KIND_SUBTYPE_ENTITIES)
    return statements


@pytest.fixture(autouse=True)
async def vote_schema(async_engine: AsyncEngine) -> AsyncGenerator[None]:
    """Create voting tables and foreign-key targets from mapped metadata.

    Using the model definitions keeps repository tests aligned with the shipped columns
    and constraints, including references to accounts, guilds, and builds.
    Install the deferred kind/subtype functions and triggers separately because
    metadata.create_all does not create those managed PostgreSQL entities.
    """
    async with async_engine.begin() as connection:
        # `builds` is in the closure through build_vote_sessions.build_id, and it carries a
        # pgvector column, so the type has to exist before the tables are created.
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await connection.run_sync(Base.metadata.create_all, tables=_TABLES)
        for statement in _kind_subtype_sql():
            await connection.execute(text(statement))
    try:
        yield
    finally:
        async with async_engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all, tables=tuple(reversed(_TABLES)))
            await connection.execute(text("DROP FUNCTION public.enforce_vote_session_kind_subtype()"))


@pytest.fixture(autouse=True)
async def referenced_rows(vote_schema: None, async_session_factory: async_sessionmaker[AsyncSession]) -> None:
    """Seed fixed account, guild, and build IDs required by vote foreign keys."""
    async with async_session_factory.begin() as session:
        await session.execute(
            insert(Account).values([{"id": account_id} for account_id in (*AUTHOR_ACCOUNT_IDS, *VOTER_ACCOUNT_IDS)])
        )
        await session.execute(insert(ServerSetting).values(server_id=GUILD_ID))
        await session.execute(
            insert(Build).values(
                id=BUILD_ID,
                category="Other",
                submission_status=BuildStatus.PENDING,
                submitter_account_id=AUTHOR_ACCOUNT_IDS[0],
            )
        )


@pytest.fixture
def repository(async_session_factory: async_sessionmaker[AsyncSession]) -> UnitOfWorkFactory[SqlAlchemyUnitOfWork]:
    return partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)


async def seed_generic_poll(
    session_factory: async_sessionmaker[AsyncSession],
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    *,
    question: str,
    visibility: VoteVisibility,
    deadline: Instant,
    menu: VoteMenu,
    guild_id: int | None = GUILD_ID,
    role_weights: Sequence[RoleWeight] = (),
    multiple_choice: bool = False,
    attach: bool = True,
) -> tuple[int, int | None]:
    """Create a poll and return its session ID and optional attached message ID."""
    session_id = await transact(
        repository,
        lambda uow: uow.votes.create_generic_session(
            author_account_id=AUTHOR_ACCOUNT_IDS[0],
            question=question,
            visibility=visibility,
            deadline=deadline,
            menu=menu,
            guild_id=guild_id,
            role_weights=role_weights,
            multiple_choice=multiple_choice,
        ),
        commit=True,
    )
    if not attach:
        return session_id, None
    message_id = 10_000 + session_id
    async with session_factory.begin() as session:
        await attach_vote_message(session, message_id=message_id, vote_session_id=session_id)
    return session_id, message_id


async def cast_ballot(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    session_id: int,
    account_id: int,
    option_id: str,
    emoji: str,
    weight: float,
) -> StoredVoteMutation | None:
    """Resolve the option the way VoteService does, then cast through the repository."""
    snapshot = await transact(repository, lambda uow: uow.votes.get(session_id))
    assert snapshot is not None
    option = snapshot.menu.option(option_id)
    assert option is not None
    assert snapshot.menu.alias_for(option_id, GUILD_ID, emoji=emoji) is not None
    return await transact(
        repository,
        lambda uow: uow.votes.cast_vote(
            session_id, Voter.account(account_id), option, weight, guild_id=GUILD_ID, emoji=emoji
        ),
        commit=True,
    )


async def test_initial_build_vote_creation_is_idempotent(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    first = await transact(
        repository,
        lambda uow: uow.votes.get_or_create_build_submission_session(
            author_account_id=99,
            thresholds=Thresholds(3, -3),
            staff_review_at=Instant.now(),
            build_id=BUILD_ID,
            changes=[("submission_status", "pending", "confirmed")],
        ),
        commit=True,
    )
    second = await transact(
        repository,
        lambda uow: uow.votes.get_or_create_build_submission_session(
            author_account_id=100,
            thresholds=Thresholds(4, -2),
            staff_review_at=Instant.now(),
            build_id=BUILD_ID,
            changes=[("submission_status", "pending", "confirmed")],
        ),
        commit=True,
    )

    async with async_session_factory() as session:
        roots = await session.scalar(text("SELECT count(*) FROM vote_sessions"))

    assert second == first
    assert roots == 1


async def test_build_maintainers_are_the_submitter_and_linked_creators(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with async_session_factory.begin() as session:
        await session.execute(
            insert(BuildCredit).values(
                [
                    {"build_id": BUILD_ID, "position": position, "name": name, "role": role, "account_id": account}
                    for position, (name, role, account) in enumerate(
                        [
                            ("Creator", "creator", VOTER_ACCOUNT_IDS[0]),
                            ("Unlinked", "creator", None),
                            ("Designer", "designer", VOTER_ACCOUNT_IDS[1]),
                        ]
                    )
                ]
            )
        )

    maintainers = await transact(repository, lambda uow: uow.votes.list_build_maintainers(BUILD_ID))

    assert maintainers == {AUTHOR_ACCOUNT_IDS[0], VOTER_ACCOUNT_IDS[0]}


async def test_target_failure_rolls_back_vote_root(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Use an existing build so unserializable target data causes the StatementError.

    A missing foreign-key target could raise the same exception without reaching
    the write whose rollback this test checks.
    """
    with pytest.raises(StatementError):
        await transact(
            repository,
            lambda uow: uow.votes.get_or_create_build_submission_session(
                author_account_id=99,
                thresholds=Thresholds(3, -3),
                staff_review_at=Instant.now(),
                build_id=BUILD_ID,
                changes=[("invalid", object(), object())],
            ),
            commit=True,
        )

    async with async_session_factory() as session:
        count = (await session.execute(text("SELECT count(*) FROM vote_sessions"))).scalar_one()
    assert count == 0


async def test_cast_vote_replaces_then_toggles_the_same_choice(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    session_id, _ = await seed_delete_log_vote(async_session_factory, pass_threshold=10, fail_threshold=-10)

    inserted = await cast_ballot(repository, session_id, 7, "approve", "👍", 1.0)
    replaced = await cast_ballot(repository, session_id, 7, "deny", "👎", 1.0)
    removed = await cast_ballot(repository, session_id, 7, "deny", "👎", 1.0)

    assert inserted is not None
    assert inserted.session.votes == {Voter.account(7): 1.0}
    assert replaced is not None
    assert replaced.session.votes == {Voter.account(7): -1.0}
    assert removed is not None
    assert removed.session.votes == {}


@pytest.mark.parametrize(
    ("option_id", "emoji", "expected_result"),
    [
        pytest.param("approve", "👍", VoteSessionResult.APPROVED, id="approved"),
        pytest.param("deny", "👎", VoteSessionResult.DENIED, id="denied"),
    ],
)
async def test_threshold_closure_freezes_the_deciding_ballot(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
    option_id: str,
    emoji: str,
    expected_result: VoteSessionResult,
) -> None:
    session_id, _ = await seed_delete_log_vote(async_session_factory, pass_threshold=1, fail_threshold=-1)

    mutation = await cast_ballot(repository, session_id, 7, option_id, emoji, 1.0)

    assert mutation is not None
    assert mutation.just_closed
    assert mutation.session.status is VoteStatus.CLOSED
    assert mutation.session.result is expected_result

    assert await cast_ballot(repository, session_id, 8, "deny", "👎", 4.0) is None
    assert await transact(repository, lambda uow: uow.votes.get(session_id)) == mutation.session


async def test_concurrent_votes_report_exactly_one_closure(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Both transactions target one row; only the vote that closes it may be recorded."""
    session_id, _ = await seed_delete_log_vote(async_session_factory, pass_threshold=1, fail_threshold=-10)

    results = await asyncio.gather(
        cast_ballot(repository, session_id, 7, "approve", "👍", 1.0),
        cast_ballot(repository, session_id, 8, "approve", "👍", 1.0),
    )

    mutations = [result for result in results if isinstance(result, StoredVoteMutation)]
    assert len(mutations) == 1
    assert mutations[0].just_closed
    assert sum(result is None for result in results) == 1

    snapshot = await transact(repository, lambda uow: uow.votes.get(session_id))
    assert snapshot is not None
    assert snapshot.status is VoteStatus.CLOSED
    assert len(snapshot.votes) == 1


async def test_generic_poll_persists_choices_tallies_and_due_closure(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    role_weights = (RoleWeight(GUILD_ID, VoteKind.GENERIC, 5, 3.0),)
    session_id, _ = await seed_generic_poll(
        async_session_factory,
        repository,
        question="Choose one",
        visibility=VoteVisibility.ANONYMOUS_HIDDEN,
        # Already past, so the poll is due the moment it opens.
        deadline=Instant.now().subtract(seconds=1),
        menu=generic_menu(GUILD_ID),
        role_weights=role_weights,
    )

    await cast_ballot(repository, session_id, 7, "one", "1️⃣", 3)
    await cast_ballot(repository, session_id, 8, "two", "2️⃣", 1)
    snapshot = await transact(repository, lambda uow: uow.votes.get(session_id))

    assert snapshot is not None
    assert snapshot.poll is not None
    assert snapshot.poll.question == "Choose one"
    assert snapshot.poll.role_weights == role_weights
    assert snapshot.raw_tallies() == {"one": 1, "two": 1}
    assert snapshot.weighted_tallies() == {"one": 3, "two": 1}
    assert [item.id for item in await transact(repository, lambda uow: uow.votes.list_due(Instant.now()))] == [
        session_id
    ]

    closed = await transact(repository, lambda uow: uow.votes.close(session_id), commit=True)
    assert closed is not None
    assert closed.just_closed
    assert closed.session.status is VoteStatus.CLOSED
    assert await transact(repository, lambda uow: uow.votes.list_due(Instant.now())) == []
    assert await cast_ballot(repository, session_id, 8, "one", "1️⃣", 4) is None
    assert await transact(repository, lambda uow: uow.votes.get(session_id)) == closed.session

    open_id, _ = await seed_generic_poll(
        async_session_factory,
        repository,
        question="Still open",
        visibility=VoteVisibility.ANONYMOUS_LIVE,
        deadline=Instant.now().add(hours=1),
        menu=generic_menu(GUILD_ID),
    )

    async def listed(guild_id: int, ended_since: Instant) -> list[int]:
        polls = await transact(
            repository, lambda uow: uow.votes.guild_polls(guild_id, ended_since=ended_since, limit=10)
        )
        return [poll.id for poll in polls]

    assert await listed(GUILD_ID, Instant.now().subtract(hours=1)) == [open_id, session_id]
    assert await listed(GUILD_ID, Instant.now().add(hours=1)) == [open_id]
    assert await listed(GUILD_ID + 1, Instant.now().subtract(hours=1)) == []


async def test_a_multiple_choice_ballot_logs_each_choice_added_or_taken_off(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    menu = generic_menu(GUILD_ID)
    session_id, _ = await seed_generic_poll(
        async_session_factory,
        repository,
        question="Choose any",
        visibility=VoteVisibility.VISIBLE_LIVE,
        deadline=Instant.now().add(hours=1),
        menu=menu,
        multiple_choice=True,
    )

    async def choose(option: VoteOption) -> VoteSessionSnapshot:
        mutation = await transact(
            repository, lambda uow: uow.votes.choose(session_id, Voter.account(7), [option], 3), commit=True
        )
        assert mutation is not None
        return mutation.session

    one, two = menu.options
    await cast_ballot(repository, session_id, 7, "one", "1️⃣", 1)
    both = await cast_ballot(repository, session_id, 7, "two", "2️⃣", 3)
    assert both is not None
    # A ballot has the weight it was last cast with, whichever choice brought it.
    assert both.session.weighted_tallies() == {"one": 3, "two": 3}
    assert (both.session.turnout, both.session.weighted_turnout) == (1, 3)

    assert (await choose(one)).raw_tallies() == {"one": 1}
    assert (await choose(two)).raw_tallies() == {"two": 1}
    removed = await transact(repository, lambda uow: uow.votes.clear_vote(session_id, Voter.account(7)), commit=True)
    assert removed is not None
    assert removed.session.selections == ()

    async with async_session_factory() as session:
        events = (
            await session.execute(
                select(VoteBallotEvent.change, VoteBallotEvent.option_identifier).order_by(VoteBallotEvent.id)
            )
        ).all()
    assert [(change.value, option) for change, option in events] == [
        ("cast", "one"),
        ("cast", "two"),
        ("clear", "two"),
        ("cast", "one"),
        ("clear", "one"),
        ("cast", "two"),
        ("clear", None),
    ]


async def test_a_poll_in_a_guild_without_settings_creates_the_settings_row(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A guild joined while the bot was offline has no settings row until something needs one."""
    unseen_guild_id = GUILD_ID + 1
    session_id, _ = await seed_generic_poll(
        async_session_factory,
        repository,
        question="New guild",
        visibility=VoteVisibility.VISIBLE_LIVE,
        deadline=Instant.now().add(hours=1),
        menu=generic_menu(None),
        guild_id=unseen_guild_id,
        attach=False,
    )

    async with async_session_factory() as session:
        assert await session.get(ServerSetting, unseen_guild_id) is not None
    snapshot = await transact(repository, lambda uow: uow.votes.get(session_id))
    assert snapshot is not None
    assert snapshot.poll is not None
    assert snapshot.poll.guild_id == unseen_guild_id


async def test_a_message_cannot_be_attached_to_two_vote_sessions(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    first_id, _ = await seed_generic_poll(
        async_session_factory,
        repository,
        question="First",
        visibility=VoteVisibility.ANONYMOUS_LIVE,
        deadline=Instant.now().add(hours=1),
        menu=generic_menu(None),
        guild_id=None,
        attach=False,
    )
    second_id, _ = await seed_generic_poll(
        async_session_factory,
        repository,
        question="Second",
        visibility=VoteVisibility.ANONYMOUS_LIVE,
        deadline=Instant.now().add(hours=1),
        menu=generic_menu(None),
        guild_id=None,
        attach=False,
    )
    async with async_session_factory.begin() as session:
        await record_vote_message(session, message_id=7_002)

    await transact(repository, lambda uow: uow.votes.attach_message(first_id, 7_002), commit=True)
    with pytest.raises(DataIntegrityError, match="different resource"):
        await transact(repository, lambda uow: uow.votes.attach_message(second_id, 7_002), commit=True)


async def _insert_vote_root(session: AsyncSession, kind: str) -> int:
    threshold = None if kind == "generic" else 3
    fail_threshold = None if kind == "generic" else -3
    return (
        await session.execute(
            text(
                "INSERT INTO vote_sessions (status, result, author_account_id, kind, pass_threshold, fail_threshold) "
                "VALUES ('open', 'pending', :author, :kind, :pass_threshold, :fail_threshold) RETURNING id"
            ),
            {
                "author": AUTHOR_ACCOUNT_IDS[0],
                "kind": kind,
                "pass_threshold": threshold,
                "fail_threshold": fail_threshold,
            },
        )
    ).scalar_one()


@pytest.mark.parametrize("invalid_shape", ["missing", "mismatched", "multiple", "duplicate_build"])
async def test_deferred_kind_subtype_invariant_rejects_invalid_final_shapes(
    async_session_factory: async_sessionmaker[AsyncSession],
    invalid_shape: str,
) -> None:
    async def commit_invalid_shape() -> None:
        async with async_session_factory.begin() as session:
            kind = "generic" if invalid_shape == "missing" else "build"
            vote_session_id = await _insert_vote_root(session, kind)

            if invalid_shape in {"multiple", "duplicate_build"}:
                await session.execute(
                    text(
                        "INSERT INTO build_vote_sessions (vote_session_id, build_id, changes) "
                        "VALUES (:id, :build_id, CAST('[]' AS jsonb))"
                    ),
                    {"id": vote_session_id, "build_id": BUILD_ID},
                )
            if invalid_shape in {"mismatched", "multiple"}:
                await session.execute(
                    text(
                        "INSERT INTO delete_log_vote_sessions "
                        "(vote_session_id, target_message_id, target_channel_id, target_server_id) "
                        "VALUES (:id, 501, 200, :guild_id)"
                    ),
                    {"id": vote_session_id, "guild_id": GUILD_ID},
                )
            if invalid_shape == "duplicate_build":
                await session.execute(
                    insert(Build).values(
                        id=BUILD_ID + 1,
                        submission_status=BuildStatus.PENDING,
                        submitter_account_id=AUTHOR_ACCOUNT_IDS[0],
                    )
                )
                await session.execute(
                    text(
                        "INSERT INTO build_vote_sessions (vote_session_id, build_id, changes) "
                        "VALUES (:id, :build_id, CAST('[]' AS jsonb))"
                    ),
                    {"id": vote_session_id, "build_id": BUILD_ID + 1},
                )

    with pytest.raises(IntegrityError):
        await commit_invalid_shape()


async def test_ballot_cannot_reference_an_option_its_session_lacks(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    session_id, _ = await seed_delete_log_vote(async_session_factory)
    with pytest.raises(IntegrityError):
        async with async_session_factory.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO votes (vote_session_id, account_id, guild_id, option_identifier, weight) "
                    "VALUES (:session, 7, :guild, 'strong_approve', 1)"
                ),
                {"session": session_id, "guild": GUILD_ID},
            )


async def test_concurrent_deletion_requests_share_one_session(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
) -> None:
    ids: list[int] = []

    async def create() -> None:
        ids.append(
            await transact(
                repository,
                lambda uow: uow.votes.create_delete_log_session(
                    author_account_id=AUTHOR_ACCOUNT_IDS[0],
                    thresholds=Thresholds(10, -10),
                    message_id=123456,
                    channel_id=123,
                    server_id=GUILD_ID,
                ),
                commit=True,
            )
        )

    async with create_task_group() as tasks:
        tasks.start_soon(create)
        tasks.start_soon(create)
    assert len(ids) == 2
    assert ids[0] == ids[1]
    await transact(repository, lambda uow: uow.votes.close(ids[0]), commit=True)
    await create()
    assert ids[2] == ids[0]


async def test_review_listing_hides_sessions_the_account_voted_in(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async def build_vote() -> int:
        return await transact(
            repository,
            lambda uow: uow.votes.get_or_create_build_submission_session(
                author_account_id=99,
                thresholds=Thresholds(3, -3),
                staff_review_at=Instant.now(),
                build_id=BUILD_ID,
                changes=[],
            ),
            commit=True,
        )

    voted = await build_vote()
    async with async_session_factory.begin() as session:
        await session.execute(update(Build).where(Build.id == BUILD_ID).values(revision=Build.revision + 1))
    unvoted = await build_vote()
    snapshot = await transact(repository, lambda uow: uow.votes.get(voted))
    assert snapshot is not None
    option = snapshot.menu.option("approve")
    assert option is not None
    await transact(repository, lambda uow: uow.votes.cast_vote(voted, Voter.account(7), option, 1.0), commit=True)

    def unvoted_by(account_id: int) -> ReviewFilters:
        return ReviewFilters(statuses=(VoteStatus.OPEN,), not_voted_by=account_id)

    mine = await transact(
        repository,
        lambda uow: uow.votes.list_reviews(unvoted_by(7), sort=ReviewSort.OLDEST, selector=FIRST_PAGE, page_size=5),
    )
    others = await transact(
        repository,
        lambda uow: uow.votes.list_reviews(unvoted_by(8), sort=ReviewSort.OLDEST, selector=FIRST_PAGE, page_size=5),
    )

    assert [item.id for item in mine.items] == [unvoted]
    assert mine.total == 1
    assert [item.id for item in others.items] == [voted, unvoted]
