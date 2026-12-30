"""Inference replay preserves identity and rejects stale or conflicting invocations."""

from functools import partial
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.builds.application.inference import InferredSpec
from squid.core.builds.domain import BuildSpec, DoorSpec
from squid.core.builds.domain.models import BuildKind
from squid.core.errors import AuthorizationError, ConflictError, JSONValue
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from tests.support.database import TEST_WORKER
from tests.support.expansion import expansion_document
from tests.support.submission_targets import seed_account_and_version
from tests.support.unit_of_work import transact


async def test_completed_run_replays_original_candidates_and_rejects_changed_input(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    repository = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    run = uuid4()
    inputs: dict[str, JSONValue] = {"model": "test", "schema_revision": 1}
    claim = await transact(
        repository, lambda uow: uow.inference_runs.begin(run, owner, inputs, capacity=1000), commit=True
    )
    claim_token = claim.token
    assert claim_token is not None
    candidates = await transact(
        repository,
        lambda uow: uow.inference_runs.complete(
            run,
            claim_token,
            (
                InferredSpec(BuildSpec(), ()),
                InferredSpec(
                    BuildSpec(
                        category=BuildKind.DOOR,
                        details=DoorSpec(door_dimensions=(3, None, None), parameterization=expansion_document()),
                    ),
                    (),
                ),
            ),
        ),
        commit=True,
    )
    replay = await transact(
        repository, lambda uow: uow.inference_runs.begin(run, owner, inputs, capacity=1000), commit=True
    )
    assert replay.token is None
    assert replay.candidates == candidates
    assert candidates[0].spec.category is None
    assert isinstance(candidates[1].spec.details, DoorSpec)
    assert candidates[1].spec.details.door_dimensions == (3, None, None)
    assert candidates[1].spec.details.parameterization == expansion_document()
    with pytest.raises(ConflictError):
        await transact(
            repository,
            lambda uow: uow.inference_runs.begin(run, owner, {"model": "different"}, capacity=1000),
            commit=True,
        )
    with pytest.raises(AuthorizationError):
        await transact(
            repository, lambda uow: uow.inference_runs.begin(run, owner + 1, inputs, capacity=1000), commit=True
        )


async def test_reclaimed_run_fences_late_completion_and_failure(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    repository = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    run = uuid4()
    first = await transact(repository, lambda uow: uow.inference_runs.begin(run, owner, {}, capacity=1000), commit=True)
    first_token = first.token
    assert first_token is not None
    with pytest.raises(ConflictError):
        await transact(repository, lambda uow: uow.inference_runs.begin(run, owner, {}, capacity=1000), commit=True)
    async with sessions.begin() as session:
        await session.execute(
            text(
                "UPDATE submission_inference_runs SET claim_expires_at = clock_timestamp() - interval '1 second' WHERE id = :id"
            ),
            {"id": run},
        )
    second = await transact(
        repository, lambda uow: uow.inference_runs.begin(run, owner, {}, capacity=1000), commit=True
    )
    second_token = second.token
    assert second_token is not None
    assert second_token != first_token
    with pytest.raises(ConflictError):
        await transact(
            repository,
            lambda uow: uow.inference_runs.complete(
                run, first_token, (InferredSpec(BuildSpec(dimensions=(1, None, None)), ()),)
            ),
            commit=True,
        )
    await transact(repository, lambda uow: uow.inference_runs.fail(run, first_token), commit=True)
    result = await transact(
        repository,
        lambda uow: uow.inference_runs.complete(
            run, second_token, (InferredSpec(BuildSpec(dimensions=(2, None, None)), ()),)
        ),
        commit=True,
    )
    assert result[0].spec.dimensions == (2, None, None)


async def test_completed_empty_run_releases_admission_capacity(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from squid.core.submissions.errors import DraftCapacityExceededError

    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    repository = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    run = uuid4()
    claim = await transact(
        repository, lambda uow: uow.inference_runs.begin(run, owner, {"purpose": "submission"}, capacity=1), commit=True
    )
    claim_token = claim.token
    assert claim_token is not None
    with pytest.raises(DraftCapacityExceededError):
        await transact(
            repository,
            lambda uow: uow.inference_runs.begin(uuid4(), owner, {"purpose": "submission"}, capacity=1),
            commit=True,
        )
    await transact(repository, lambda uow: uow.inference_runs.complete(run, claim_token, ()), commit=True)
    next_claim = await transact(
        repository,
        lambda uow: uow.inference_runs.begin(uuid4(), owner, {"purpose": "submission"}, capacity=1),
        commit=True,
    )
    next_claim_token = next_claim.token
    assert next_claim_token is not None


async def test_uncategorized_candidates_wait_for_staff_review(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    repository = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    uncategorized, categorized = uuid4(), uuid4()
    for run, spec in ((uncategorized, BuildSpec()), (categorized, BuildSpec(category=BuildKind.DOOR))):
        claim = await transact(
            repository,
            lambda uow, run=run: uow.inference_runs.begin(run, owner, {"purpose": "submission"}, capacity=1000),
            commit=True,
        )
        token = claim.token
        assert token is not None
        await transact(
            repository,
            lambda uow, run=run, token=token, spec=spec: uow.inference_runs.complete(
                run, token, (InferredSpec(spec, ()),)
            ),
            commit=True,
        )

    async def page(account: int | None, selector: PageSelector = FIRST_PAGE, *, page_size: int = 1) -> Page[UUID]:
        listed = await transact(
            repository,
            lambda uow: uow.inference_runs.list_active(owner=account, selector=selector, page_size=page_size),
        )
        return Page(tuple(run.id for run in listed.items), listed.total, listed.next, listed.prev)

    assert (await page(None)).items == (uncategorized,)
    retained = await transact(repository, lambda uow: uow.inference_runs.get(uncategorized))
    assert retained is not None
    assert retained.awaiting_review
    first = await page(owner)
    assert first.items == (uncategorized,)
    assert first.total == 2
    assert first.next is not None
    second = await page(owner, first.next.selector())
    assert second.items == (categorized,)
    assert second.next is None
    assert second.prev is not None
    assert (await page(owner, second.prev.selector())).items == first.items

    more = [uuid4() for _ in range(10)]
    for run in more:
        await transact(
            repository,
            lambda uow, run=run: uow.inference_runs.begin(run, owner, {"purpose": "submission"}, capacity=1000),
            commit=True,
        )
    first_ten = await page(owner, page_size=10)
    assert first_ten.next is not None
    rest = await page(owner, first_ten.next.selector(), page_size=10)
    assert len(first_ten.items) == 10
    assert len(rest.items) == 2
    assert set(first_ten.items + rest.items) == {uncategorized, categorized, *more}

    later = Instant.now().add(days=7, days_assumed_24h_ok=True)
    await transact(
        repository, lambda uow: uow.inference_runs.finish_review(uncategorized, expires_at=later), commit=True
    )
    assert (await page(None)).items == ()
    reviewed = await transact(repository, lambda uow: uow.inference_runs.get(uncategorized))
    assert reviewed is not None
    assert not reviewed.awaiting_review
